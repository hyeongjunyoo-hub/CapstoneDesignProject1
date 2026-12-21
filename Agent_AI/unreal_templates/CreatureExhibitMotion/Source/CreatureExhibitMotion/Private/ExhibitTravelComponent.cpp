#include "ExhibitTravelComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/World.h"
#include "WallPath.h"

AExhibitSwimmer::AExhibitSwimmer()
{
    ExhibitMotion = CreateDefaultSubobject<UExhibitTravelComponent>(TEXT("ExhibitMotion"));
    GetSkeletalMeshComponent()->SetMobility(EComponentMobility::Movable);
}

UExhibitTravelComponent::UExhibitTravelComponent()
{
    PrimaryComponentTick.bCanEverTick = true;
}

void UExhibitTravelComponent::BeginPlay()
{
    Super::BeginPlay();
    Mesh = GetOwner()->FindComponentByClass<USkeletalMeshComponent>();
    if (Mesh.IsValid()) BaseAnimRate = Mesh->GlobalAnimRateScale;
    PreviewStart();
}

void UExhibitTravelComponent::EndPlay(const EEndPlayReason::Type Reason)
{
    if (Mesh.IsValid()) Mesh->GlobalAnimRateScale = BaseAnimRate;
    Super::EndPlay(Reason);
}

void UExhibitTravelComponent::PreviewStart()
{
    Phase = 0;
    HasFloor = false;
    ApplyPose(0, true);
}

void UExhibitTravelComponent::TickComponent(float Delta, ELevelTick TickType, FActorComponentTickFunction* Tick)
{
    Super::TickComponent(Delta, TickType, Tick);
    Phase = std::fmod(Phase + Delta * std::max(0.f, TravelRate) / std::max(.25f, LoopSeconds), 1.);
    ApplyPose(Delta, false);
}

void UExhibitTravelComponent::ApplyPose(float Delta, bool Snap)
{
    AActor* Owner = GetOwner();
    if (!Owner || !GetWorld()) return;
    if (Mesh.IsValid()) Mesh->GlobalAnimRateScale = BaseAnimRate * FMath::Max(0.f, SwimRate);

    FTransform View = FallbackView;
    if (IsValid(ProjectionRig) && ProjectionRig != Owner)
    {
        const FTransform& Rig = ProjectionRig->GetActorTransform();
        View = FTransform(Rig.GetRotation(), Rig.TransformPosition(FVector(0,0,50)), Rig.GetScale3D());
    }
    const WallPath::Settings Settings{static_cast<WallPath::Shape>(PathShape), WallCenterCm, WallWidthCm,
        WallMidHeightCm, WallHeightCm, ViewDistanceCm, DepthSwingCm};
    const auto Position = [&](double P) {
        const auto V = WallPath::Sample(Settings, P);
        return View.TransformPosition(FVector(V.X,V.Y,V.Z));
    };
    FVector World = Position(Phase);
    if (PathShape == EExhibitPath::FloorCrawl)
    {
        FHitResult Hit;
        FCollisionQueryParams Query(SCENE_QUERY_STAT(ExhibitFloor), true, Owner);
        if (ProjectionRig) Query.AddIgnoredActor(ProjectionRig);
        const FVector Up(0,0,1);
        const auto Objects = FCollisionObjectQueryParams(ECC_WorldStatic);
        if (GetWorld()->LineTraceSingleByObjectType(Hit, World+Up*150., World-Up*3000., Objects, Query)
            && Hit.ImpactNormal.Z > .65)
        {
            LastFloor = Hit.ImpactPoint.Z;
            HasFloor = true;
        }
        World.Z = (HasFloor ? LastFloor : View.GetTranslation().Z - FloorBelowViewCm * View.GetScale3D().Z) + FootOffsetCm;
    }

    FRotator Facing = Owner->GetActorRotation();
    if (PathShape == EExhibitPath::VerticalBob)
        Facing = FRotator(0, View.Rotator().Yaw + ForwardYaw, 0);
    else
    {
        const FVector Tangent = Position(Phase+.0001) - Position(Phase-.0001);
        if (!FVector(Tangent.X,Tangent.Y,0).IsNearlyZero())
        {
            Facing = Tangent.Rotation();
            Facing.Yaw += ForwardYaw;
            Facing.Pitch = PathShape == EExhibitPath::FloorCrawl ? 0. :
                FMath::Clamp(Facing.Pitch, -double(MaxPitch), double(MaxPitch));
            Facing.Roll = PathShape == EExhibitPath::FloorCrawl ? 0. : BankDegrees * std::sin(WallPath::Tau*Phase);
        }
    }
    if (!Snap) Facing = FMath::RInterpConstantTo(Owner->GetActorRotation(), Facing, Delta, 95.f);
    Owner->SetActorLocationAndRotation(World, Facing, false);
}

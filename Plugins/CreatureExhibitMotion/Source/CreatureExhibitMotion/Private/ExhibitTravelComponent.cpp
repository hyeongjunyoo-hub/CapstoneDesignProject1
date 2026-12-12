#include "ExhibitTravelComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/SkeletalMesh.h"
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
    PlacedStartOffset = FVector::ZeroVector;
    FloorPlacementOffset = 0;
    bHasFloorPlacementOffset = false;
    bPassageInitialized = false;
    PassageCompletedCrossings = 0;
    PassageLastExitTime = -1000000;
    ApplyPose(0, true);
}

void UExhibitTravelComponent::TickComponent(float Delta, ELevelTick TickType, FActorComponentTickFunction* Tick)
{
    Super::TickComponent(Delta, TickType, Tick);
    const double Direction = bReverseTravel ? -1. : 1.;
    Phase = std::fmod(Phase + Direction * Delta * std::max(0.f, TravelRate) / std::max(.25f, LoopSeconds), 1.);
    if (Phase < 0.) Phase += 1.;
    ApplyPose(Delta, false);
}

void UExhibitTravelComponent::ApplyPose(float Delta, bool Snap)
{
    AActor* Owner = GetOwner();
    if (!Owner || !GetWorld()) return;
    // Blueprint SCS components can be reconstructed by Details edits during PIE.
    // Rebind the current mesh instead of keeping the stale BeginPlay component.
    USkeletalMeshComponent* CurrentMesh = Owner->FindComponentByClass<USkeletalMeshComponent>();
    if (Mesh.Get() != CurrentMesh)
    {
        Mesh = CurrentMesh;
        if (CurrentMesh) BaseAnimRate = CurrentMesh->GlobalAnimRateScale;
    }
    if (Mesh.IsValid()) Mesh->GlobalAnimRateScale = BaseAnimRate * FMath::Max(0.f, SwimRate);

    FTransform View = FallbackView;
    if (IsValid(ProjectionRig) && ProjectionRig != Owner)
    {
        const FTransform& Rig = ProjectionRig->GetActorTransform();
        View = FTransform(Rig.GetRotation(), Rig.TransformPosition(FVector(0,0,50)), Rig.GetScale3D());
    }
    if (bScreenPassage)
    {
        ApplyPassage(Delta, Snap, View);
        return;
    }
    const WallPath::Settings Settings{static_cast<WallPath::Shape>(PathShape), WallCenterCm, WallWidthCm,
        WallMidHeightCm, WallHeightCm, ViewDistanceCm, DepthSwingCm};
    const auto PathPosition = [&](double P) {
        const auto V = WallPath::Sample(Settings, P);
        return View.TransformPosition(FVector(V.X,V.Y,V.Z));
    };
    if (Snap && bStartFromPlacedLocation)
        PlacedStartOffset = Owner->GetActorLocation() - PathPosition(0);
    const auto Position = [&](double P) {
        return PathPosition(P) + (bStartFromPlacedLocation ? PlacedStartOffset : FVector::ZeroVector);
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
        const double FloorZ = (HasFloor ? LastFloor : View.GetTranslation().Z - FloorBelowViewCm * View.GetScale3D().Z) + FootOffsetCm;
        if (bStartFromPlacedLocation && !bHasFloorPlacementOffset)
        {
            FloorPlacementOffset = World.Z - FloorZ;
            bHasFloorPlacementOffset = true;
        }
        World.Z = FloorZ + (bStartFromPlacedLocation ? FloorPlacementOffset : 0.);
    }

    FRotator Facing = Owner->GetActorRotation();
    if (PathShape == EExhibitPath::VerticalBob)
        Facing = FRotator(0, View.Rotator().Yaw + ForwardYaw, 0);
    else
    {
        const FVector Tangent = (Position(Phase+.0001) - Position(Phase-.0001)) * (bReverseTravel ? -1. : 1.);
        if (!FVector(Tangent.X,Tangent.Y,0).IsNearlyZero())
        {
            Facing = Tangent.Rotation();
            Facing.Yaw += ForwardYaw;
            Facing.Pitch = PathShape == EExhibitPath::FloorCrawl ? 0. :
                FMath::Clamp(Facing.Pitch, -double(MaxPitch), double(MaxPitch));
            Facing.Roll = PathShape == EExhibitPath::FloorCrawl ? 0. : BankDegrees * std::sin(WallPath::Tau*Phase);
        }
    }
    if (Snap && bStartFromPlacedLocation) Facing = Owner->GetActorRotation();
    else if (!Snap) Facing = FMath::RInterpConstantTo(Owner->GetActorRotation(), Facing, Delta, 95.f);
    Owner->SetActorLocationAndRotation(World, Facing, false);
}

bool UExhibitTravelComponent::IsVisibleOnExhibit() const
{
    const AActor* Owner = GetOwner();
    const USkeletalMeshComponent* Body = Owner ? Owner->FindComponentByClass<USkeletalMeshComponent>() : nullptr;
    if (!Body || !Body->GetSkeletalMeshAsset() || !IsValid(ProjectionRig)) return true; // Missing calibration must not release another creature.
    TInlineComponentArray<USceneComponent*> Components(ProjectionRig);
    const USceneComponent* Eye = nullptr;
    for (const USceneComponent* C : Components)
        if (C->GetFName() == FName(TEXT("DefaultViewPoint"))) { Eye = C; break; }
    if (!Eye) return true;
    const FVector EyePosition = Eye->GetComponentLocation();
    // Physics/culling bounds can contain distant helper bones. Leave those settings intact;
    // use imported geometry bounds with an explicit safety margin for passage scheduling.
    const FBoxSphereBounds Geometry = Body->GetSkeletalMeshAsset()->GetBounds().TransformBy(Body->GetComponentTransform());
    const FVector Center = Geometry.Origin;
    const double Radius = Geometry.SphereRadius + FMath::Max(0.f, PassageExitPaddingCm);
    int32 Screens = 0;
    for (const USceneComponent* C : Components)
    {
        if (!C->GetName().StartsWith(TEXT("Screen_"))) continue;
        ++Screens;
        const FTransform T = C->GetComponentTransform();
        const FVector Corners[] = {
            T.TransformPosition(FVector(0,-.5,-.5)), T.TransformPosition(FVector(0,.5,-.5)),
            T.TransformPosition(FVector(0,.5,.5)), T.TransformPosition(FVector(0,-.5,.5))};
        bool Intersects = true;
        for (int32 I = 0; I < 4; ++I)
        {
            FPlane Plane(EyePosition, Corners[I], Corners[(I+1)%4]);
            if (Plane.PlaneDot(T.GetLocation()) < 0) Plane = Plane.Flip();
            if (Plane.PlaneDot(Center) < -Radius) { Intersects = false; break; }
        }
        const FVector Forward = (T.GetLocation()-EyePosition).GetSafeNormal();
        if (Intersects && FVector::DotProduct(Center-EyePosition, Forward) >= -Radius) return true;
    }
    return Screens == 0;
}

bool UExhibitTravelComponent::CanEnterPassage() const
{
    if (IsVisibleOnExhibit()) return false;
    const UExhibitTravelComponent* Other = IsValid(PassagePartner) ? PassagePartner->FindComponentByClass<UExhibitTravelComponent>() : nullptr;
    if (!Other || !Other->bScreenPassage) return true;
    if (Other->PassageState == EExhibitPassageState::PlacedDeparture || Other->PassageState == EExhibitPassageState::Crossing || Other->IsVisibleOnExhibit()) return false;
    if (GetWorld()->GetTimeSeconds()-Other->PassageLastExitTime < PassageHandoffGapSeconds) return false;
    // The creature that left first gets the next turn; deterministic tie breaking avoids double entry.
    if (Other->PassageState == EExhibitPassageState::Waiting)
    {
        if (Other->PassageLastExitTime < PassageLastExitTime-.001f) return false;
        if (FMath::IsNearlyEqual(Other->PassageLastExitTime, PassageLastExitTime, .001f) &&
            Other->GetOwner()->GetName().Compare(GetOwner()->GetName()) < 0) return false;
    }
    return true;
}

void UExhibitTravelComponent::ApplyPassage(float Delta, bool Snap, const FTransform& View)
{
    AActor* Owner = GetOwner();
    const double RegularDirection = bReverseTravel ? -1. : 1.;
    if (Snap || !bPassageInitialized)
    {
        const FVector Local = View.InverseTransformPosition(Owner->GetActorLocation());
        PassageRadius = FMath::Max(100., FVector2D(Local.X,Local.Y).Size());
        PassageHeight = Local.Z;
        PassageAngle = std::atan2(Local.Y, Local.X);
        PassageStartAngle = PassageAngle;
        PassageHalfAngle = FMath::DegreesToRadians(FMath::Clamp(double(PassageHalfAngleDegrees),140.,175.));
        const double ModelForward = FMath::DegreesToRadians(-double(ForwardYaw));
        const FVector LocalForward = View.InverseTransformVectorNoScale(Owner->GetActorQuat().RotateVector(FVector(std::cos(ModelForward),std::sin(ModelForward),0)));
        const FVector PositiveTangent(-std::sin(PassageAngle),std::cos(PassageAngle),0);
        // Keep the placed facing on the first departure; regular opposing passes start after an offscreen turn.
        PassageDirection = FVector::DotProduct(LocalForward,PositiveTangent) < 0 ? -1. : 1.;
        PassageStageSeconds = 0;
        PassageState = EExhibitPassageState::PlacedDeparture;
        bPassageInitialized = true;
        return;
    }
    if (TravelRate <= 0) return;
    const double ScaledDelta = Delta * FMath::Max(0.f, TravelRate);
    const double Duration = FMath::Max(1.f, PassageCrossingSeconds);
    double Height = PassageHeight;
    double FacingDirection = PassageDirection;
    bool ReachedExit = false;
    if (PassageState == EExhibitPassageState::PlacedDeparture || PassageState == EExhibitPassageState::Crossing)
    {
        const double End = PassageDirection*PassageHalfAngle;
        const double Candidate = PassageAngle + PassageDirection*2.*PassageHalfAngle*ScaledDelta/Duration;
        PassageAngle = PassageDirection > 0 ? FMath::Min(Candidate,End) : FMath::Max(Candidate,End);
        const double Total = FMath::Max(.0001,std::abs(End-PassageStartAngle));
        const double Progress = FMath::Clamp(std::abs(PassageAngle-PassageStartAngle)/Total,0.,1.);
        Height += PassageBobHeightCm*std::sin(WallPath::Tau*Progress)*std::sin(PI*Progress);
        ReachedExit = std::abs(PassageAngle-End) < .00001;
    }
    else if (PassageState == EExhibitPassageState::Returning)
    {
        PassageStageSeconds += ScaledDelta;
        const double Progress = FMath::Clamp(PassageStageSeconds/PassageReturnSeconds,0.,1.);
        PassageAngle = FMath::Lerp(PassageReturnStart,PassageReturnEnd,Progress);
        FacingDirection = std::abs(PassageReturnEnd-PassageReturnStart) < .0001 ? RegularDirection : FMath::Sign(PassageReturnEnd-PassageReturnStart);
        if (Progress >= 1.)
        {
            PassageState = EExhibitPassageState::Waiting;
            PassageStageSeconds = 0;
            const uint32 Seed = HashCombine(GetTypeHash(Owner->GetFName()), GetTypeHash(PassageCompletedCrossings));
            FRandomStream Random(Seed);
            PassageRequiredWait = FMath::Max(0., double(PassageWaitSeconds) + Random.FRandRange(-PassageWaitVariationSeconds,PassageWaitVariationSeconds));
        }
    }
    else
    {
        FacingDirection = RegularDirection;
        PassageStageSeconds += Delta;
        if (PassageStageSeconds >= PassageRequiredWait && CanEnterPassage())
        {
            PassageDirection = RegularDirection;
            PassageAngle = -PassageDirection*PassageHalfAngle;
            PassageStartAngle = PassageAngle;
            PassageStageSeconds = 0;
            PassageState = EExhibitPassageState::Crossing;
        }
    }
    const FVector Local(PassageRadius*std::cos(PassageAngle),PassageRadius*std::sin(PassageAngle),Height);
    const FVector Tangent = View.TransformVectorNoScale(FVector(-std::sin(PassageAngle)*FacingDirection,std::cos(PassageAngle)*FacingDirection,0));
    FRotator Facing = Tangent.Rotation();
    Facing.Yaw += ForwardYaw;
    Facing.Roll = BankDegrees*std::sin(PassageAngle)*.5;
    Facing = FMath::RInterpConstantTo(Owner->GetActorRotation(),Facing,Delta,95.f);
    Owner->SetActorLocationAndRotation(View.TransformPosition(Local),Facing,false);
    if (ReachedExit && !IsVisibleOnExhibit())
    {
        ++PassageCompletedCrossings;
        PassageLastExitTime = GetWorld()->GetTimeSeconds();
        PassageState = EExhibitPassageState::Returning;
        PassageStageSeconds = 0;
        PassageReturnStart = PassageAngle;
        const double Entry = -RegularDirection*PassageHalfAngle;
        double Difference = FMath::UnwindRadians(Entry-PassageAngle);
        PassageReturnEnd = PassageAngle+Difference; // The short rear arc stays outside all three walls.
        PassageReturnSeconds = FMath::Max(4.,Duration*std::abs(Difference)/(2.*PassageHalfAngle));
    }
}

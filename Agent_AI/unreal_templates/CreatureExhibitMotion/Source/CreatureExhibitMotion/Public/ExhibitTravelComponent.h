#pragma once
#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "Animation/SkeletalMeshActor.h"
#include "ExhibitTravelComponent.generated.h"

UENUM(BlueprintType)
enum class EExhibitPath : uint8 { Orbit, FigureEight, VerticalBob, FloorCrawl };

UCLASS(ClassGroup=(Exhibit), meta=(BlueprintSpawnableComponent))
class CREATUREEXHIBITMOTION_API UExhibitTravelComponent : public UActorComponent
{
    GENERATED_BODY()
public:
    UExhibitTravelComponent();
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion", meta=(ClampMin="0"))
    float SwimRate = 1;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion", meta=(ClampMin="0"))
    float TravelRate = 1;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion")
    EExhibitPath PathShape = EExhibitPath::Orbit;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion", meta=(ClampMin="0.25", Units="s"))
    float LoopSeconds = 30;
    // Horizontal positions are measured along the unfolded left/front/right surface.
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Wall", meta=(ClampMin="0", ClampMax="1020", Units="cm"))
    float WallWidthCm = 240;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Wall", meta=(ClampMin="-510", ClampMax="510", Units="cm"))
    float WallCenterCm = 0;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Wall", meta=(ClampMin="0", ClampMax="240", Units="cm"))
    float WallHeightCm = 30;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Wall", meta=(ClampMin="-120", ClampMax="120", Units="cm"))
    float WallMidHeightCm = 0;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Depth", meta=(ClampMin="1", Units="cm"))
    float ViewDistanceCm = 440;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Depth", meta=(ClampMin="0", Units="cm"))
    float DepthSwingCm = 100;
    UPROPERTY(EditInstanceOnly, BlueprintReadWrite, Category="Exhibit Motion|Calibration")
    TObjectPtr<AActor> ProjectionRig;
    // World pose of the viewpoint when working outside an nDisplay level.
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Calibration")
    FTransform FallbackView = FTransform::Identity;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Orientation", meta=(Units="deg"))
    float ForwardYaw = 0;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Orientation", meta=(ClampMin="0", ClampMax="60"))
    float MaxPitch = 15;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Orientation", meta=(ClampMin="0", ClampMax="30"))
    float BankDegrees = 3;
    // Bottom-contact offset from the FBX pivot, in world cm.
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Floor", meta=(Units="cm"))
    float FootOffsetCm = 0;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Exhibit Motion|Floor", meta=(Units="cm"))
    float FloorBelowViewCm = 200;
    UFUNCTION(BlueprintCallable, CallInEditor, Category="Exhibit Motion")
    void PreviewStart();
    virtual void TickComponent(float Delta, ELevelTick TickType, FActorComponentTickFunction* Tick) override;
protected:
    virtual void BeginPlay() override;
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
private:
    double Phase = 0;
    float BaseAnimRate = 1;
    bool HasFloor = false;
    double LastFloor = 0;
    TWeakObjectPtr<USkeletalMeshComponent> Mesh;
    void ApplyPose(float Delta, bool Snap);
};

UCLASS()
class CREATUREEXHIBITMOTION_API AExhibitSwimmer : public ASkeletalMeshActor
{
    GENERATED_BODY()
public:
    AExhibitSwimmer();
    UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category="Exhibit Motion")
    TObjectPtr<UExhibitTravelComponent> ExhibitMotion;
};

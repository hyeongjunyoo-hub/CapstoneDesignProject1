"""Blender·Unreal 전달에서 공유하는 주기/경로. 외부 라이브러리 없음."""
import math


def pulse_distance(phase, strength=.3):
    # 속도는 1-strength*cos(phase). 양수이며 한 주기 평균 속도는 1.
    return phase-strength*math.sin(phase)


def path_sample(seconds, period, radius, duration, motion=None):
    phase=2*math.pi*seconds/period
    angle=2*math.pi*(seconds/ duration-.3*period/(2*math.pi*duration)*math.sin(phase))
    aspect, lift={'bell_pulse':(.65,.32),'body_wave':(.58,.04),'fins_only':(.78,.10),
                  'fins_tail':(.88,.06)}.get(motion,(1,0))
    x,y=math.cos(angle),math.sin(angle)
    yaw=angle+math.pi/2+math.atan2((1-aspect)*x*y, y*y+aspect*x*x)
    return (radius*x, radius*aspect*y, radius*lift*math.sin(2*angle)), yaw


def fin_angle(seconds, period, segment, side, degrees):
    return side*math.radians(degrees)*math.sin(2*math.pi*seconds/period-segment*.55)


def stroke_phase(phase, rhythm):
    """한 주기 동안의 추진·이완 속도를 달리하고 루프 경계에서 속도를 연결한다."""
    skew={'steady':0,'stroke_glide':.72,'slow_sweep':-.45,'short_pulse':.85}[rhythm]
    return phase + skew*math.sin(phase)

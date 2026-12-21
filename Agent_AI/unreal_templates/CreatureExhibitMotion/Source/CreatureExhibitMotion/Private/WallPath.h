#pragma once
#include <algorithm>
#include <cmath>

namespace WallPath
{
constexpr double Tau = 6.2831853071795864769;
// Distances are relative to DefaultViewPoint in NDC_DeepSea_3Wall.
// Use 350 cm of each 355 cm side, matching the measured exhibit.
constexpr double Front = 100., HalfWidth = 160., Side = 350., HalfHeight = 120.;
enum class Shape { Orbit, FigureEight, VerticalBob, FloorCrawl };
struct Settings {
    Shape Mode;
    double Center, Width, MidHeight, Height, Distance, Depth;
};
struct Point { double X, Y, Z; };

inline double WallAngle(double u)
{
    u = std::clamp(u, -HalfWidth-Side, HalfWidth+Side);
    const double x = Front - std::max(0., std::abs(u) - HalfWidth);
    return std::atan2(std::clamp(u, -HalfWidth, HalfWidth), x);
}

inline Point Sample(const Settings& s, double phase)
{
    const bool vertical = s.Mode == Shape::VerticalBob;
    const double w = vertical ? 0. : std::clamp(s.Width, 0., 2.*(HalfWidth+Side));
    const double center = std::clamp(s.Center, -HalfWidth-Side+w*.5, HalfWidth+Side-w*.5);
    const double left = WallAngle(center - w*.5), right = WallAngle(center + w*.5);
    const double a = phase * Tau;
    const double theta = (left+right)*.5 + (right-left)*.5*std::sin(a);
    const double c = std::cos(theta), sn = std::sin(theta);
    // Distance along the viewing ray to its first wall.
    const double wall = 1./std::max(c/Front, std::abs(sn)/HalfWidth);
    const double distance = std::max(1.,s.Distance);
    const double depth = vertical ? 0. : std::clamp(s.Depth, 0., distance*1.8);
    const double wave = s.Mode == Shape::FigureEight ? std::sin(2.*a) : std::cos(a);
    const double r = distance + depth*.5*wave;
    const double h = std::clamp(s.Height, 0., 2.*HalfHeight);
    const double mid = std::clamp(s.MidHeight, -HalfHeight+h*.5, HalfHeight-h*.5);
    const double z = mid + h*.5*std::sin(vertical ? a : 2.*a);
    return {r*c, r*sn, r*z/wall};
}
}

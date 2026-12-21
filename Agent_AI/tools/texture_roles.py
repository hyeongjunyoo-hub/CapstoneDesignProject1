"""명시적 파일명의 분리 맵만 구분한다. 합본 채널을 추정하지 않는다."""

from pathlib import Path


def known_maps(paths):
    found = {}
    separate = [Path(p) for p in paths if not Path(p).name.lower().endswith('_metallic_roughness.png')]
    for role, endings in {'color': ('_texture.png', '_basecolor.png', '_base_color.png', '_albedo.png'),
                          'roughness': ('_texture_roughness.png', '_roughness.png'),
                          'metallic': ('_texture_metallic.png', '_metallic.png')}.items():
        matches = [p for p in separate if p.name.lower().endswith(endings)
                   or p.name.lower() == {'color': 'basecolor.png', 'roughness': 'roughness.png',
                                          'metallic': 'metallic.png'}[role]]
        if len(matches) == 1:
            found[role] = matches[0]
    return found

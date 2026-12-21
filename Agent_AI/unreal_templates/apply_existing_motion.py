"""Run in Unreal Editor with one existing exhibit creature selected."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    import unreal
    folder = Path(__file__).resolve().parent
    runpy.run_path(str(folder/'rigged_swim_builder.py'))['configure_selected_motion'](folder, unreal)

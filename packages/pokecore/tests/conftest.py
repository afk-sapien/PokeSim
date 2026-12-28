import os

# These need a local folder of Gold, Silver or Crystal ROMs, which are never committed.
collect_ignore = [] if os.environ.get('POKESIM_CORE_GEN2_ROMS') else ['test_gen2_roms.py', 'test_gen2_maps_roms.py',
                                                                   'test_gen2_hooks_roms.py', 'test_gen2_naming_roms.py']
# These also run on Red, Blue and Yellow from POKESIM_CORE_ROMS.
if not (os.environ.get('POKESIM_CORE_GEN2_ROMS') or os.environ.get('POKESIM_CORE_ROMS')):
    collect_ignore += ['test_save_roms.py', 'test_cable_roms.py', 'test_sprites_roms.py', 'test_romdata_roms.py',
                       'test_screens_roms.py', 'test_save_summary_roms.py']

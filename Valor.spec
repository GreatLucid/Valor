# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all

datas = [('valor.ico', '.'), ('assets', 'assets'), ('help', 'help'), ('models/kokoro/kokoro-v1.0.onnx', 'models/kokoro'), ('models/kokoro/voices-v1.0.bin', 'models/kokoro'), ('valor_driver_profile.json', '.'), ('valor_baselines.json', '.'), ('valor_corner_maps.json', '.'), ('valor_turn_profiles.json', '.'), ('valor_combo_meta.json', '.'), ('valor_track_geometry.json', '.'), ('baselines', 'baselines')]
binaries = []
hiddenimports = ['pyaudio', 'kokoro_voice_engine', 'kokoro_onnx', 'onnxruntime', 'onnxruntime.capi._pybind_state', 'espeakng_loader', 'phonemizer', 'misaki', 'segments', 'csvw', 'language_tags', 'team_hub_engine', 'team_hub_controller', 'team_hub_semantics', 'baseline_pack_engine', 'report_engine']
hiddenimports += collect_submodules('pygame')
hiddenimports += collect_submodules('speech_recognition')
hiddenimports += collect_submodules('irsdk')
hiddenimports += collect_submodules('keyboard')
tmp_ret = collect_all('kokoro_onnx')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('onnxruntime')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('espeakng_loader')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('phonemizer')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('misaki')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('segments')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('csvw')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('language_tags')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Valor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['valor.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Valor',
)

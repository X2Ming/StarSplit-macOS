from PyInstaller.utils.hooks import collect_submodules

analysis = Analysis(
    ["app.py"],
    datas=[("starless.jsx", "."), ("photoshop.applescript", ".")],
    hiddenimports=collect_submodules("imagecodecs"),
    excludes=["tkinter", "matplotlib", "pytest"],
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="StarSplit", console=False)
collection = COLLECT(exe, analysis.binaries, analysis.datas, name="StarSplit")
app = BUNDLE(
    collection,
    name="星野分离.app",
    bundle_identifier="com.x2ming.starsplit",
    info_plist={
        "NSAppleEventsUsageDescription": "批量去星需要调用 Photoshop 中的 StarXTerminator 处理照片副本。",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "3",
        "NSHighResolutionCapable": True,
    },
)

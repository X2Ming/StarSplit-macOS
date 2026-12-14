from pathlib import Path
from datetime import datetime
import pythoncom
import win32com.client
import time
import subprocess
import tempfile
import numpy as np
import tifffile as tif
from PIL import Image, ImageOps

EXTENSIONS = {".tif", ".tiff", ".jpg", ".jpeg"}


def read_image(path):
    if path.suffix.lower() in {".jpg", ".jpeg"}:
        with Image.open(path) as image:
            if image.mode not in ("RGB", "L"):
                raise ValueError("仅支持 RGB 或灰度照片")
            return np.array(ImageOps.exif_transpose(image)), dict(
                iccprofile=image.info.get("icc_profile"),
                resolution=image.info.get("dpi", (72, 72)), resolutionunit="INCH")
    with tif.TiffFile(path) as image:
        page = image.pages[0]
        if len(image.pages) != 1 or page.photometric not in (1, 2) or page.extrasamples:
            raise ValueError("请使用单页 RGB 或灰度 TIFF，移除额外通道")
        if page.tags.valueof(274, 1) != 1:
            raise ValueError("请先将 TIFF 旋转到正常方向")
        if page.dtype.name not in ("uint8", "uint16", "float32"):
            raise ValueError("仅支持 8 位、16 位或 32 位浮点图像")
        pixels = page.asarray(maxworkers=2)
        if page.planarconfig == 2 and pixels.ndim == 3:
            pixels = np.moveaxis(pixels, 0, -1)
        info = dict(iccprofile=page.tags.valueof(34675))
        if 282 in page.tags and 283 in page.tags:
            info.update(resolution=(page.tags[282].value, page.tags[283].value),
                        resolutionunit=page.tags.valueof(296, 2))
        return pixels, info


def write_image(path, data, info):
    tif.imwrite(path, data, photometric="rgb" if data.ndim == 3 else "minisblack",
                compression="deflate", metadata=None, maxworkers=2, **info)


def difference(source, background):
    result = np.empty_like(source)
    for start in range(0, len(source), 256):
        rows = slice(start, start + 256)
        a, b = source[rows], background[rows]
        result[rows] = np.maximum(a, b) - np.minimum(a, b)
    return result


class PhotoshopError(RuntimeError):
    pass


def run_photoshop(executable, work, status):
    pythoncom.CoInitialize()
    try:
        started = time.monotonic()
        launched = False
        while True:
            try:
                app = win32com.client.GetActiveObject("Photoshop.Application")
                app._FlagAsMethod("DoJavaScriptFile")
                installed = Path(str(app.Path))
                break
            except pythoncom.com_error as exc:
                if exc.hresult == -2147221021 and not launched:
                    status("启动 Photoshop")
                    startup = subprocess.STARTUPINFO()
                    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE
                    subprocess.Popen([str(executable)], startupinfo=startup)
                    launched = True
                if time.monotonic() - started > 120:
                    raise PhotoshopError("无法连接 Photoshop，请检查启动窗口或弹窗") from exc
                time.sleep(0.5)
        if installed.resolve() != executable.parent.resolve():
            raise PhotoshopError("当前运行的是其他版本的 Photoshop，请切换版本后重试")
        status("StarXTerminator 去星")
        script = work / "starless.jsx"
        script.write_bytes(Path(__file__).with_name("starless.jsx").read_bytes())
        app.DoJavaScriptFile(str(script.resolve()))
    except pythoncom.com_error as exc:
        raise PhotoshopError("Photoshop 脚本执行失败：" + str(exc)) from exc
    finally:
        pythoncom.CoUninitialize()
    report = work / "status.txt"
    if not report.exists():
        raise PhotoshopError("Photoshop 未返回结果，请检查插件")
    message = report.read_text(encoding="utf-8-sig").strip()
    if message != "ok":
        raise PhotoshopError(message)


def create_batch(parent):
    base = datetime.now().strftime("星野分离_%Y%m%d_%H%M%S")
    number = 1
    while True:
        batch = parent / (base if number == 1 else f"{base}_{number}")
        try:
            batch.mkdir(parents=True)
            break
        except FileExistsError:
            number += 1
    try:
        (batch / "背景").mkdir()
        (batch / "星点").mkdir()
    except OSError:
        if (batch / "背景").is_dir():
            (batch / "背景").rmdir()
        batch.rmdir()
        raise
    return batch


def save_pair(work, output, stem, background, stars, info):
    bg = work / "background.tif"
    points = work / "stars.tif"
    write_image(bg, background, info)
    write_image(points, stars, info)
    number = 1
    while True:
        name = f"{stem}.tif" if number == 1 else f"{stem}_{number}.tif"
        target = output / "背景" / name
        other = output / "星点" / name
        if not target.exists() and not other.exists():
            break
        number += 1
    # Windows 同卷重命名会拒绝覆盖。第二份发布失败时撤回第一份。
    bg.rename(target)
    try:
        points.rename(other)
    except OSError:
        target.rename(bg)
        raise
    return target


def process(path, output, paired, photoshop, status):
    status("读取原图")
    original, info = read_image(path)
    with tempfile.TemporaryDirectory(dir=output, prefix=".processing-") as temp:
        work = Path(temp)
        if paired:
            status("匹配去星背景")
            matches = [p for p in paired.glob("*.tif*") if p.stem.casefold() == path.stem.casefold()
                       and p.suffix.lower() in (".tif", ".tiff")]
            if len(matches) != 1 or matches[0].samefile(path):
                raise ValueError("请提供唯一的同名去星 TIFF，并与原图分开存放")
            bg_path = matches[0]
        else:
            status("Photoshop · StarXTerminator 去星")
            source = work / "input.tif"
            bg_path = work / "starless.tif"
            write_image(source, original, info)
            run_photoshop(photoshop, work, status)
        background, bg_info = read_image(bg_path)
        if original.shape != background.shape or original.dtype != background.dtype:
            raise ValueError("原图和背景的尺寸、通道或位深不一致")
        if paired and info["iccprofile"] != bg_info["iccprofile"]:
            raise ValueError("原图和背景的 ICC 配置不一致")
        status("差值提取星点")
        stars = difference(original, background)
        status("写入无损 TIFF")
        return save_pair(work, output, path.stem, background, stars, info)

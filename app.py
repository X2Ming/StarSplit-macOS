import sys
import plistlib
from pathlib import Path
from PySide6.QtCore import Qt, QSettings, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QComboBox, QVBoxLayout,
    QHBoxLayout, QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog,
    QProgressBar, QMessageBox, QAbstractItemView
)
from engine import create_batch, process, EXTENSIONS, PhotoshopError


def photoshop_candidates():
    saved = QSettings().value("photoshop", "")
    if saved:
        yield Path(saved)
    for root in (Path("/Applications"), Path.home() / "Applications"):
        yield from root.glob("Adobe Photoshop*.app")
        yield from root.glob("Adobe Photoshop*/Adobe Photoshop*.app")


def detect_plugin(folder):
    # RC-Astro 的安装器会在 Adobe 共享目录中创建目录符号链接。
    for root in (folder / "RC-Astro", folder):
        if not root.is_dir():
            continue
        for item in root.rglob("*"):
            if "starxterminator" in item.name.casefold() and item.suffix.lower() in (".plugin", ".filter") and item.exists():
                return item.resolve()
    return None


def is_photoshop(bundle):
    try:
        with (bundle / "Contents/Info.plist").open("rb") as stream:
            metadata = plistlib.load(stream)
        return metadata.get("CFBundleIdentifier", "").lower().startswith("com.adobe.photoshop") and (
            metadata.get("CFBundleExecutable", "").lower().startswith("adobe photoshop"))
    except (OSError, plistlib.InvalidFileException):
        return False


def detect_installation(rescan=False):
    common = Path("Library/Application Support/Adobe/Plug-Ins/CC")
    shared = detect_plugin(Path("/") / common) or detect_plugin(Path.home() / common)
    standalone = None if shared else detect_plugin(Path("/Applications/RC-Astro"))
    saved = QSettings().value("photoshop", "")
    options = []
    for app in dict.fromkeys(photoshop_candidates()):
        if not is_photoshop(app):
            continue
        plugin = shared or detect_plugin(app.parent / "Plug-ins") or detect_plugin(app / "Contents/PlugIns")
        if not rescan and saved and app == Path(saved):
            return app, plugin or standalone
        score = (bool(plugin), "beta" not in app.name.lower(), app.name)
        options.append((score, app, plugin))
    if not options:
        return None, shared
    _, app, plugin = max(options, key=lambda option: option[0])
    QSettings().setValue("photoshop", str(app))
    return app, plugin or standalone


class Worker(QThread):
    update = Signal(int, str)
    progress = Signal(int)

    def __init__(self, files, output, paired, photoshop):
        super().__init__()
        self.files, self.output, self.paired, self.photoshop = files, output, paired, photoshop
        self.completed = {}

    def run(self):
        for i, path in enumerate(self.files):
            if self.isInterruptionRequested():
                break
            try:
                dest = process(path, self.output, self.paired, self.photoshop,
                               lambda msg: self.update.emit(i, msg))
                self.completed[i] = dest
                self.update.emit(i, "已完成 · " + dest.name)
            except PhotoshopError as exc:
                self.update.emit(i, "失败 · " + str(exc))
                self.progress.emit(i + 1)
                break
            except Exception as exc:
                self.update.emit(i, "失败 · " + str(exc))
            self.progress.emit(i + 1)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("星野分离  ·  StarXTerminator")
        self.setAcceptDrops(True)
        self.resize(860, 600)
        self.files = []
        self.worker = self.output = self.paired = None
        self.controls = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)

        def row():
            box = QHBoxLayout()
            layout.addLayout(box)
            return box

        def button(box, title, action):
            control = QPushButton(title)
            control.clicked.connect(action)
            box.addWidget(control)
            self.controls.append(control)
            return control

        top = row()
        title = QLabel("星野分离")
        title.setStyleSheet("font-size:24px;font-weight:bold")
        top.addWidget(title)
        top.addStretch()
        self.mode = QComboBox()
        self.mode.addItems(["Photoshop 自动去星", "使用已有去星背景"])
        self.controls.append(self.mode)
        top.addWidget(self.mode)
        self.mode.currentIndexChanged.connect(self.refresh)
        config = row()
        self.engine = QLabel()
        config.addWidget(self.engine, 1)
        self.scan = button(config, "重新检测", lambda: self.refresh(rescan=True))
        self.choose = button(config, "选择 Photoshop", self.configure)
        inputs = row()
        button(inputs, "添加照片", self.photos)
        button(inputs, "添加文件夹", self.folder)
        inputs.addStretch()
        button(inputs, "移除选中", self.remove)
        button(inputs, "清空", lambda: self.reset([]))
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["原图  ·  可拖入 TIFF、JPEG 或文件夹", "处理状态"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAcceptDrops(False)
        self.table.cellDoubleClicked.connect(self.inspect)
        layout.addWidget(self.table, 1)
        output = row()
        self.destination = QLabel()
        output.addWidget(self.destination, 1)
        button(output, "更改位置", self.pick_output)
        button(output, "恢复默认", lambda: self.set_output(None))
        self.set_output(None)
        layout.addWidget(QLabel("每批新建一个文件夹，全部无损 TIFF 按「背景」和「星点」分开保存，同名配对。"))
        self.bar = QProgressBar()
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        bottom = row()
        self.status = QLabel("等待添加原图")
        bottom.addWidget(self.status, 1)
        self.reveal = button(bottom, "打开结果", self.open_output)
        self.reveal.setEnabled(False)
        self.stop = button(bottom, "本张完成后停止", self.cancel)
        self.controls.remove(self.stop)
        self.stop.hide()
        self.start = button(bottom, "开始处理", self.begin)
        self.start.setObjectName("primary")
        self.refresh()

    def refresh(self, index=None, rescan=False):
        paired = self.mode.currentIndex() == 1
        self.scan.setVisible(not paired)
        if not paired:
            self.photoshop, plugin = detect_installation(rescan)
        self.choose.setText("选择背景文件夹" if paired else "选择 Photoshop")
        if paired:
            detail = str(self.paired or "选择存有同名去星 TIFF 的文件夹")
        else:
            detail = str(self.photoshop or "请选择已安装 StarXTerminator 的 Photoshop.app")
        tooltip = detail
        if not paired and self.photoshop:
            detail = self.photoshop.stem + ("  ·  已找到 StarXTerminator 文件" if plugin else "  ·  请确认已安装 StarXTerminator")
            if plugin:
                tooltip += "\n" + str(plugin)
            else:
                tooltip += "\n已有去星 TIFF 时，可切换到「使用已有去星背景」。"
        self.engine.setText(self.fontMetrics().elidedText(detail, Qt.ElideRight, 460))
        self.engine.setToolTip(tooltip)

    def configure(self):
        if self.mode.currentIndex():
            name = QFileDialog.getExistingDirectory(self, "选择同名去星 TIFF 所在文件夹")
            if name:
                self.paired = Path(name)
        else:
            name = QFileDialog.getOpenFileName(self, "选择 Photoshop", "/Applications", "应用程序 (*.app)")[0]
            if name:
                if not is_photoshop(Path(name)):
                    QMessageBox.warning(self, "无法识别", "请选择 Adobe Photoshop 应用程序。")
                    return
                QSettings().setValue("photoshop", name)
        self.refresh()

    def pick_output(self):
        folder = QFileDialog.getExistingDirectory(self, "选择输出父目录")
        if folder:
            self.set_output(Path(folder))

    def set_output(self, path):
        self.output = path
        label = str(path or (self.files[0].parent if self.files else "首张原图所在目录")) + " / 星野分离_日期_时间"
        self.destination.setText("保存到  " + self.fontMetrics().elidedText(label, Qt.ElideMiddle, 460))
        self.destination.setToolTip(label)

    def dragEnterEvent(self, event):
        if self.start.isEnabled() and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self.start.isEnabled():
            self.add([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
            event.acceptProposedAction()

    def photos(self):
        self.add(QFileDialog.getOpenFileNames(self, "选择原图", "", "照片 (*.tif *.tiff *.jpg *.jpeg)")[0])

    def folder(self):
        name = QFileDialog.getExistingDirectory(self, "选择原图文件夹")
        if name:
            self.add([name])

    def add(self, names):
        files = dict.fromkeys(self.files)
        try:
            for name in names:
                path = Path(name)
                for file in sorted(path.iterdir()) if path.is_dir() else [path]:
                    if file.is_file() and file.suffix.lower() in EXTENSIONS:
                        files[file.resolve()] = None
        except OSError as exc:
            QMessageBox.warning(self, "无法读取", str(exc))
        if len(files) != len(self.files):
            self.reset(list(files))

    def remove(self):
        selected = {index.row() for index in self.table.selectedIndexes()}
        self.reset([p for i, p in enumerate(self.files) if i not in selected])

    def reset(self, files):
        self.files = files
        self.set_output(self.output)
        self.worker = None
        self.reveal.setEnabled(False)
        self.table.setRowCount(len(files))
        for i, path in enumerate(files):
            item = QTableWidgetItem(path.name)
            item.setToolTip(str(path))
            self.table.setItem(i, 0, item)
            self.mark(i, "等待处理")
        self.status.setText(f"已添加 {len(files)} 张")
        self.bar.setValue(0)

    def mark(self, i, text):
        item = QTableWidgetItem(text)
        item.setToolTip(text)
        self.table.setItem(i, 1, item)

    def begin(self):
        self.refresh()
        paired = self.mode.currentIndex() == 1
        if not self.files:
            return self.photos()
        if not (self.paired if paired else self.photoshop):
            return self.configure()
        try:
            batch = create_batch(self.output or self.files[0].parent)
        except OSError as exc:
            QMessageBox.warning(self, "无法创建批次，请更改保存位置", str(exc))
            return
        self.reset(self.files)
        self.bar.setRange(0, len(self.files))
        for control in self.controls:
            control.setEnabled(False)
        self.stop.setEnabled(True)
        self.stop.show()
        self.worker = Worker(self.files[:], batch, self.paired if paired else None, self.photoshop)
        self.worker.update.connect(self.mark)
        self.worker.progress.connect(self.advance)
        self.worker.finished.connect(self.done)
        self.advance(0)
        self.worker.start()

    def advance(self, n):
        self.bar.setValue(n)
        self.status.setText(f"已处理 {n} / {len(self.files)}")

    def cancel(self):
        self.worker.requestInterruption()
        self.stop.setEnabled(False)

    def done(self):
        for control in self.controls:
            control.setEnabled(True)
        self.stop.hide()
        ok = len(self.worker.completed)
        self.reveal.setEnabled(ok > 0)
        self.status.setText(f"成功 {ok}  ·  失败 {self.bar.value()-ok}  ·  待处理 {len(self.files)-self.bar.value()}")

    def open_output(self):
        path = self.worker.output
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def inspect(self, row, column):
        if self.worker and not self.worker.isRunning() and row in self.worker.completed:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.worker.completed[row].parent)))
        elif self.table.item(row, 1).text().startswith("失败"):
            QMessageBox.information(self, self.files[row].name, self.table.item(row, 1).text())

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.cancel()
            event.ignore()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setOrganizationName("StarSplit")
    app.setApplicationName("StarSplit")
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QWidget {background:#141922;color:#e1e7f1;font:13px 'PingFang SC'}
        QPushButton,QComboBox {background:#263140;border:1px solid #374559;border-radius:6px;padding:8px 14px}
        QPushButton:hover {background:#354961}
        QPushButton#primary {background:#7be2cd;color:#102623;font-weight:bold}
        QPushButton:disabled {color:#768297}
        QTableWidget {background:#191f2a;gridline-color:#2c3746;selection-background-color:#314862}
        QHeaderView::section {background:#232d3a;color:#bdcde4;padding:6px;border:0}
        QProgressBar {background:#303946;border:0} QProgressBar::chunk {background:#7be2cd}
    """)
    window = Window()
    window.show()
    sys.exit(app.exec())

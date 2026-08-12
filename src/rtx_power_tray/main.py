from __future__ import annotations

import argparse
import sys

from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from .app import MainWindow
from .controller import RtxController

SERVER_NAME = "rtx-power-tray-instance"


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RTX Power Tray")
    parser.add_argument("--minimized", action="store_true")
    return parser.parse_args()


def notify_existing_instance() -> bool:
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if not socket.waitForConnected(250):
        return False
    socket.write(b"show")
    socket.waitForBytesWritten(250)
    socket.disconnectFromServer()
    return True


def create_instance_server(window: MainWindow) -> QLocalServer:
    server = QLocalServer(window)
    if not server.listen(SERVER_NAME):
        QLocalServer.removeServer(SERVER_NAME)
        if not server.listen(SERVER_NAME):
            raise RuntimeError("Не удалось создать канал единственного экземпляра.")
    server.newConnection.connect(window.show_window)
    return server


def main() -> int:
    arguments = parse_arguments()
    application = QApplication(sys.argv)
    application.setApplicationName("RTX Power Tray")
    application.setQuitOnLastWindowClosed(False)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "RTX Power Tray", "Системный трей недоступен.")
        return 1
    if notify_existing_instance():
        return 0

    window = MainWindow(RtxController())
    instance_server = create_instance_server(window)
    window.instance_server = instance_server
    window.tray.show()
    if not arguments.minimized:
        window.show()
    return application.exec()

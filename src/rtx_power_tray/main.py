from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from .app import MainWindow
from .controller import RtxController

SERVER_NAME = "rtx-power-tray-instance"


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RTX Power Tray")
    parser.add_argument("--minimized", action="store_true")
    return parser.parse_args()


def notify_existing_instance(*, show: bool = True) -> bool:
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if not socket.waitForConnected(250):
        return False
    if show:
        socket.write(b"show")
        socket.flush()
        # Keep the named pipe open until the other process consumes the request.
        if socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            socket.waitForDisconnected(1000)
    socket.disconnectFromServer()
    return True


def create_instance_server(window: MainWindow) -> QLocalServer:
    server = QLocalServer(window)
    if not server.listen(SERVER_NAME):
        QLocalServer.removeServer(SERVER_NAME)
        if not server.listen(SERVER_NAME):
            raise RuntimeError("Не удалось создать канал единственного экземпляра.")

    def handle_client(client: QLocalSocket) -> None:
        def read_request() -> None:
            if client.bytesAvailable() >= 4:
                if client.read(4) == b"show":
                    window.show_window()
                client.close()

        client.disconnected.connect(client.deleteLater)
        client.readyRead.connect(read_request)
        QTimer.singleShot(1000, client, client.abort)
        read_request()

    def accept_connections() -> None:
        while server.hasPendingConnections():
            handle_client(server.nextPendingConnection())

    server.newConnection.connect(accept_connections)
    return server


def main() -> int:
    arguments = parse_arguments()
    application = QApplication(sys.argv)
    application.setApplicationName("RTX Power Tray")
    application.setQuitOnLastWindowClosed(False)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "RTX Power Tray", "Системный трей недоступен.")
        return 1
    if notify_existing_instance(show=not arguments.minimized):
        return 0

    window = MainWindow(RtxController())
    instance_server = create_instance_server(window)
    window.instance_server = instance_server
    recorder = window.diagnostics.recorder
    application.aboutToQuit.connect(recorder.stop)
    recorder.start()
    window.tray.show()
    if not arguments.minimized:
        window.show()
    return application.exec()

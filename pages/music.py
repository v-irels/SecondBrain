"""Spotify playback, search, queue, and playlist controls."""

import logging

from PySide6.QtCore import QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from pages.common import PageIconLabel, add_page_header
from spotify_service import (
    SpotifyError,
    add_to_playlist,
    add_to_queue,
    connect_spotify,
    disconnect_spotify,
    get_current_playback,
    has_spotify_credentials,
    load_music_snapshot,
    playback_command,
    search_tracks,
)


SPOTIFY_DASHBOARD_URL = "https://developer.spotify.com/dashboard"


class _MusicWorker(QThread):
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, operation, *args, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.args = args

    def run(self):
        try:
            self.result.emit(self.operation(*self.args))
        except SpotifyError as error:
            self.failed.emit(str(error))
        except Exception as error:
            logging.getLogger(__name__).exception(
                "Spotify background operation failed"
            )
            self.failed.emit(
                f"Spotify could not finish: {type(error).__name__}: {error}"
            )


class MusicPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._worker = None
        self._refresh_after_worker = False
        self._connected = False
        self._selected_track = None
        self._playback = None
        self._duration_ms = 0
        self._progress_ms = 0
        self._is_playing = False
        self._active_device = False

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 24, 30, 24)
        root.setSpacing(12)
        add_page_header(
            root,
            "Music",
            "Your Spotify listening, queue, and playlist tools in one place.",
            "music",
        )

        connection_card = QFrame()
        connection_card.setObjectName("card")
        connection = QHBoxLayout(connection_card)
        connection.setContentsMargins(15, 11, 15, 11)
        connection.setSpacing(12)
        connection.addWidget(PageIconLabel("music", 34))
        connection_copy = QVBoxLayout()
        connection_copy.setSpacing(2)
        connection_title = QLabel("Connect a music service")
        connection_title.setObjectName("section")
        self.connection_status = QLabel()
        self.connection_status.setObjectName("muted")
        self.connection_status.setWordWrap(True)
        connection_copy.addWidget(connection_title)
        connection_copy.addWidget(self.connection_status)
        connection.addLayout(connection_copy, 1)

        self.provider_box = QComboBox()
        self.provider_box.addItem("Spotify", "spotify")
        self.provider_box.addItem("Apple Music", "apple")
        self.provider_box.setMinimumWidth(140)
        connection.addWidget(self.provider_box)
        self.connect_button = QPushButton("Connect Spotify")
        self.connect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        connection.addWidget(self.connect_button)
        self.setup_button = QPushButton("Developer Dashboard")
        self.setup_button.setObjectName("ghost")
        self.setup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        connection.addWidget(self.setup_button)
        root.addWidget(connection_card)

        player_card = QFrame()
        player_card.setObjectName("card")
        player = QVBoxLayout(player_card)
        player.setContentsMargins(17, 15, 17, 15)
        player.setSpacing(10)

        track_row = QHBoxLayout()
        track_row.setSpacing(15)
        self.cover_art = QFrame()
        self.cover_art.setObjectName("albumArt")
        self.cover_art.setFixedSize(112, 112)
        cover_layout = QVBoxLayout(self.cover_art)
        cover_layout.setContentsMargins(2, 2, 2, 2)
        self.cover_icon = PageIconLabel("music", 72)
        self.cover_icon.setObjectName("albumArtIcon")
        self.cover_image = QLabel()
        self.cover_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_image.setScaledContents(True)
        self.cover_image.setFixedSize(106, 106)
        self.cover_image.hide()
        cover_layout.addWidget(
            self.cover_icon, alignment=Qt.AlignmentFlag.AlignCenter
        )
        cover_layout.addWidget(
            self.cover_image, alignment=Qt.AlignmentFlag.AlignCenter
        )
        track_row.addWidget(self.cover_art)

        track_copy = QVBoxLayout()
        track_copy.setSpacing(4)
        now_playing = QLabel("NOW PLAYING")
        now_playing.setObjectName("kicker")
        self.track_title = QLabel("Nothing playing")
        self.track_title.setObjectName("section")
        self.track_title.setWordWrap(True)
        self.track_artist = QLabel(
            "Connect Spotify to see the current track and album art."
        )
        self.track_artist.setObjectName("muted")
        self.track_artist.setWordWrap(True)
        self.device_label = QLabel("")
        self.device_label.setObjectName("muted")
        track_copy.addWidget(now_playing)
        track_copy.addWidget(self.track_title)
        track_copy.addWidget(self.track_artist)
        track_copy.addWidget(self.device_label)
        track_copy.addStretch()
        track_row.addLayout(track_copy, 1)
        player.addLayout(track_row)

        progress_row = QHBoxLayout()
        self.elapsed_label = QLabel("0:00")
        self.elapsed_label.setObjectName("muted")
        self.progress = QSlider(Qt.Orientation.Horizontal)
        self.progress.setRange(0, 1000)
        self.progress.setEnabled(False)
        self.duration_label = QLabel("0:00")
        self.duration_label.setObjectName("muted")
        progress_row.addWidget(self.elapsed_label)
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.duration_label)
        player.addLayout(progress_row)

        controls = QHBoxLayout()
        controls.addStretch()
        self.previous_button = self._control_button("Previous")
        self.play_button = self._control_button("Play")
        self.next_button = self._control_button("Next")
        controls.addWidget(self.previous_button)
        controls.addWidget(self.play_button)
        controls.addWidget(self.next_button)
        controls.addStretch()
        player.addLayout(controls)
        root.addWidget(player_card)

        lower = QHBoxLayout()
        lower.setSpacing(12)
        self.search_card, search_layout = self._card(
            "Search music", "Find a track and add it to your listening queue."
        )
        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search songs, artists, or albums")
        self.search_button = QPushButton("Search")
        search_row.addWidget(self.search_input, 1)
        search_row.addWidget(self.search_button)
        search_layout.addLayout(search_row)
        self.search_results = QListWidget()
        self.search_results.setObjectName("inset")
        self._empty_item(
            self.search_results, "Connect Spotify to search its music catalog."
        )
        search_layout.addWidget(self.search_results, 1)

        playlist_row = QHBoxLayout()
        self.playlist_box = QComboBox()
        self.playlist_box.addItem("Connect Spotify to load playlists")
        self.add_to_playlist_button = QPushButton("Add to playlist")
        self.add_to_playlist_button.setObjectName("ghost")
        self.queue_track_button = QPushButton("Add to queue")
        self.queue_track_button.setObjectName("ghost")
        playlist_row.addWidget(self.playlist_box, 1)
        playlist_row.addWidget(self.add_to_playlist_button)
        playlist_row.addWidget(self.queue_track_button)
        search_layout.addLayout(playlist_row)
        lower.addWidget(self.search_card, 1)

        self.queue_card, queue_layout = self._card(
            "Queue", "See what is coming up next on your Spotify device."
        )
        self.queue_list = QListWidget()
        self.queue_list.setObjectName("inset")
        self._empty_item(
            self.queue_list, "Your queue will appear here after Spotify is connected."
        )
        queue_layout.addWidget(self.queue_list, 1)
        lower.addWidget(self.queue_card, 1)
        root.addLayout(lower, 1)

        self.setup_button.clicked.connect(self._open_spotify_dashboard)
        self.provider_box.currentIndexChanged.connect(self._provider_changed)
        self.connect_button.clicked.connect(self._connect_or_disconnect)
        self.search_button.clicked.connect(self._search)
        self.search_input.returnPressed.connect(self._search)
        self.search_results.currentItemChanged.connect(self._selection_changed)
        self.search_results.itemDoubleClicked.connect(
            lambda _item: self._add_selected_to_queue()
        )
        self.add_to_playlist_button.clicked.connect(self._add_selected_to_playlist)
        self.queue_track_button.clicked.connect(self._add_selected_to_queue)
        self.previous_button.clicked.connect(
            lambda: self._send_command("previous")
        )
        self.play_button.clicked.connect(self._toggle_playback)
        self.next_button.clicked.connect(lambda: self._send_command("next"))
        self.progress.sliderReleased.connect(self._seek)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(20_000)
        self._poll_timer.timeout.connect(self._refresh_playback)
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(1000)
        self._progress_timer.timeout.connect(self._tick_progress)
        self.setup_button.setEnabled(True)
        self.connect_button.setEnabled(True)
        self.connection_status.setText(
            "Spotify is not connected. Connect your account to enable playback, "
            "search, playlists, and queue."
        )
        self._set_controls_enabled(False)

    @staticmethod
    def _card(title: str, subtitle: str):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(15, 13, 15, 13)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("section")
        heading.addWidget(title_label, 1)
        layout.addLayout(heading)
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("muted")
        subtitle_label.setWordWrap(True)
        layout.addWidget(subtitle_label)
        return card, layout

    @staticmethod
    def _control_button(label: str):
        button = QPushButton(label)
        button.setObjectName("ghost")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setEnabled(False)
        return button

    @staticmethod
    def _empty_item(widget: QListWidget, text: str):
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        widget.addItem(item)

    def _provider_changed(self, _index: int = -1):
        spotify_selected = self.provider_box.currentData() == "spotify"
        self.setup_button.setEnabled(spotify_selected)
        if not spotify_selected:
            self._poll_timer.stop()
            self._progress_timer.stop()
            self.connection_status.setText(
                "Apple Music uses a separate MusicKit integration and is not "
                "connected in this version."
            )
            self.connect_button.setText("Connect Spotify")
            self._set_controls_enabled(False)
            self.connect_button.setEnabled(False)
            return
        self.connect_button.setEnabled(True)
        self.refresh()

    def refresh(self):
        if self.provider_box.currentData() != "spotify":
            return
        try:
            self._connected = has_spotify_credentials()
        except SpotifyError as error:
            self._connected = False
            self.connection_status.setText(str(error))
            self._set_controls_enabled(False)
            return
        self.connect_button.setText(
            "Disconnect Spotify" if self._connected else "Connect Spotify"
        )
        if not self._connected:
            self._poll_timer.stop()
            self._progress_timer.stop()
            self.connection_status.setText(
                "Spotify is not connected. Connect your account to enable playback, "
                "search, playlists, and queue."
            )
            self._clear_music_data()
            self._set_controls_enabled(False)
            self.connect_button.setEnabled(True)
            return
        self.connection_status.setText("Loading Spotify…")
        self._set_controls_enabled(False)
        self._run(load_music_snapshot, self._snapshot_loaded)

    def _run(self, operation, on_success, *args, refresh_after=False):
        if self._worker is not None:
            self._refresh_after_worker = (
                self._refresh_after_worker or refresh_after
            )
            return
        self._refresh_after_worker = refresh_after
        worker = _MusicWorker(operation, *args, parent=self)
        self._worker = worker
        worker.result.connect(on_success)
        worker.failed.connect(self._operation_failed)
        worker.finished.connect(self._worker_finished)
        self._set_busy(True)
        worker.start()

    def _worker_finished(self):
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self._set_busy(False)
        if self._refresh_after_worker and self._connected:
            self._refresh_after_worker = False
            QTimer.singleShot(0, self.refresh)

    def _set_busy(self, busy: bool):
        spotify_selected = self.provider_box.currentData() == "spotify"
        self.connect_button.setEnabled(spotify_selected and not busy)
        self.setup_button.setEnabled(spotify_selected and not busy)
        self._set_controls_enabled(self._connected and not busy)

    def _set_controls_enabled(self, enabled: bool):
        self.search_input.setEnabled(enabled)
        self.search_button.setEnabled(enabled)
        self.queue_track_button.setEnabled(
            enabled and self._selected_track is not None
        )
        self.add_to_playlist_button.setEnabled(
            enabled
            and self._selected_track is not None
            and bool(self.playlist_box.currentData())
        )
        self.playlist_box.setEnabled(
            enabled and self.playlist_box.count() > 0
        )
        self.progress.setEnabled(
            enabled and self._duration_ms > 0 and self._playback is not None
        )
        has_device = enabled and self._active_device
        self.previous_button.setEnabled(has_device)
        self.next_button.setEnabled(has_device)
        self.play_button.setEnabled(has_device)

    def _connect_or_disconnect(self):
        if self._connected:
            try:
                disconnect_spotify()
            except SpotifyError as error:
                self.connection_status.setText(str(error))
                return
            self._connected = False
            self._poll_timer.stop()
            self._progress_timer.stop()
            self.connect_button.setText("Connect Spotify")
            self.connection_status.setText(
                "Spotify was disconnected from SecondBrain. You can also remove "
                "SecondBrain from Spotify account settings to revoke access."
            )
            self._clear_music_data()
            self._set_controls_enabled(False)
            return
        self.connection_status.setText("Opening Spotify sign-in in your browser…")
        self._run(connect_spotify, self._connection_complete, refresh_after=True)

    def _connection_complete(self, message: str):
        self._connected = True
        self.connect_button.setText("Disconnect Spotify")
        self.connection_status.setText(message)

    def _operation_failed(self, message: str):
        self.connection_status.setText(message)
        self.connection_status.setProperty("error", True)
        self.connection_status.style().unpolish(self.connection_status)
        self.connection_status.style().polish(self.connection_status)

    def _snapshot_loaded(self, snapshot: dict):
        self._connected = True
        self._playback_updated(
            (snapshot.get("playback"), snapshot.get("artwork", b""))
        )
        self._populate_queue(snapshot.get("queue", []))
        self._populate_playlists(snapshot.get("playlists", []))
        errors = snapshot.get("errors", {})
        if errors:
            self.connection_status.setText(
                "Spotify connected. " + " ".join(errors.values())
            )
        else:
            self.connection_status.setText("Connected to Spotify.")
        if self.isVisible():
            self._poll_timer.start()
            self._progress_timer.start()
        self._set_controls_enabled(self._worker is None)

    def _refresh_playback(self):
        if not self._connected or self.provider_box.currentData() != "spotify":
            return
        self._run(get_current_playback, self._playback_updated)

    def _playback_updated(self, result):
        playback, artwork = result
        self._playback = playback
        item = playback.get("item") if playback else None
        device = playback.get("device") if playback else None
        self._active_device = bool(
            device and device.get("is_active") and not device.get("is_restricted")
        )
        if not item:
            self.track_title.setText("Nothing playing")
            self.track_artist.setText(
                "Start a track on an active Spotify device to use playback controls."
            )
            self.device_label.setText(
                f"Device: {device.get('name')}"
                if device and device.get("name")
                else "No active Spotify device"
            )
            self._duration_ms = 0
            self._progress_ms = 0
            self._is_playing = False
            self._show_artwork(b"")
            self._render_progress()
            self._set_controls_enabled(
                self._connected and self._worker is None
            )
            return

        self.track_title.setText(item.get("name") or "Unknown track")
        artists = ", ".join(
            artist.get("name", "")
            for artist in item.get("artists", [])
            if artist.get("name")
        )
        self.track_artist.setText(artists or "Unknown artist")
        self.device_label.setText(
            f"Playing on {device.get('name')}"
            if device and device.get("name")
            else "Spotify playback"
        )
        self._duration_ms = int(item.get("duration_ms") or 0)
        self._progress_ms = int(playback.get("progress_ms") or 0)
        self._is_playing = bool(playback.get("is_playing"))
        self.play_button.setText("Pause" if self._is_playing else "Play")
        self._show_artwork(artwork)
        self._render_progress()
        self._set_controls_enabled(self._connected and self._worker is None)

    def _show_artwork(self, data: bytes):
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            self.cover_icon.hide()
            self.cover_image.setPixmap(
                pixmap.scaled(
                    self.cover_image.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.cover_image.show()
        else:
            self.cover_image.clear()
            self.cover_image.hide()
            self.cover_icon.show()

    def _populate_queue(self, tracks: list[dict]):
        self.queue_list.clear()
        if not tracks:
            self._empty_item(self.queue_list, "Your Spotify queue is empty.")
            return
        for track in tracks[:20]:
            item = QListWidgetItem(self._track_label(track))
            item.setToolTip(item.text())
            self.queue_list.addItem(item)

    def _populate_playlists(self, playlists: list[dict]):
        self.playlist_box.clear()
        if not playlists:
            self.playlist_box.addItem("No private playlists found")
            self.playlist_box.setItemData(0, None)
            return
        for playlist in playlists:
            self.playlist_box.addItem(
                playlist.get("name") or "Untitled playlist",
                playlist.get("id"),
            )

    def _search(self):
        query = self.search_input.text().strip()
        if not query:
            self.connection_status.setText("Enter a song, artist, or album to search.")
            return
        self.connection_status.setText("Searching Spotify…")
        self._run(search_tracks, self._search_complete, query)

    def _search_complete(self, tracks: list[dict]):
        self.search_results.clear()
        if not tracks:
            self._empty_item(self.search_results, "No matching tracks found.")
        for track in tracks:
            item = QListWidgetItem(self._track_label(track))
            item.setData(Qt.ItemDataRole.UserRole, track)
            item.setToolTip(item.text())
            self.search_results.addItem(item)
        self.connection_status.setText(
            f"Found {len(tracks)} track{'s' if len(tracks) != 1 else ''}."
        )
        self._selection_changed(self.search_results.currentItem(), None)
        self._set_controls_enabled(self._connected)

    @staticmethod
    def _track_label(track: dict) -> str:
        title = track.get("name") or "Unknown track"
        artists = ", ".join(
            artist.get("name", "")
            for artist in track.get("artists", [])
            if artist.get("name")
        ) or "Unknown artist"
        album = track.get("album", {}).get("name")
        return f"{title}\n{artists}" + (f" · {album}" if album else "")

    def _selection_changed(self, current, _previous):
        self._selected_track = (
            current.data(Qt.ItemDataRole.UserRole) if current else None
        )
        self._set_controls_enabled(
            self._connected and self._worker is None
        )

    def _add_selected_to_queue(self):
        if not self._selected_track:
            return
        self.connection_status.setText("Adding track to your Spotify queue…")
        self._run(
            add_to_queue,
            lambda _result: self.connection_status.setText("Track added to queue."),
            self._selected_track.get("uri", ""),
            refresh_after=True,
        )

    def _add_selected_to_playlist(self):
        if not self._selected_track:
            return
        playlist_id = self.playlist_box.currentData()
        if not playlist_id:
            self.connection_status.setText("Choose a private playlist first.")
            return
        self.connection_status.setText("Adding track to your playlist…")
        self._run(
            add_to_playlist,
            lambda _result: self.connection_status.setText(
                "Track added to playlist."
            ),
            playlist_id,
            self._selected_track.get("uri", ""),
            refresh_after=True,
        )

    def _send_command(self, command: str):
        self._run(
            playback_command,
            lambda _result: None,
            command,
            refresh_after=True,
        )

    def _toggle_playback(self):
        self._send_command("pause" if self._is_playing else "play")

    def _seek(self):
        if self._duration_ms <= 0:
            return
        position_ms = round(self.progress.value() / 1000 * self._duration_ms)
        self._run(
            playback_command,
            lambda _result: None,
            "seek",
            position_ms,
            refresh_after=True,
        )

    def _tick_progress(self):
        if self._is_playing:
            self._progress_ms = min(
                self._duration_ms, self._progress_ms + 1000
            )
        self._render_progress()

    def _render_progress(self):
        duration = self._duration_ms
        progress = min(self._progress_ms, duration) if duration else 0
        self.elapsed_label.setText(self._format_time(progress))
        self.duration_label.setText(self._format_time(duration))
        if not self.progress.isSliderDown():
            self.progress.setValue(
                round(progress / duration * 1000) if duration else 0
            )
        self.progress.setEnabled(
            self._connected and duration > 0 and self._playback is not None
        )

    @staticmethod
    def _format_time(milliseconds: int) -> str:
        total_seconds = max(0, milliseconds // 1000)
        minutes, seconds = divmod(total_seconds, 60)
        return f"{minutes}:{seconds:02d}"

    def _clear_music_data(self):
        self._playback = None
        self._duration_ms = 0
        self._progress_ms = 0
        self._is_playing = False
        self._active_device = False
        self.track_title.setText("Nothing playing")
        self.track_artist.setText("Connect Spotify to see the current track and album art.")
        self.device_label.clear()
        self.play_button.setText("Play")
        self._show_artwork(b"")
        self._render_progress()
        self.search_results.clear()
        self._empty_item(
            self.search_results, "Connect Spotify to search its music catalog."
        )
        self.queue_list.clear()
        self._empty_item(
            self.queue_list, "Your queue will appear here after Spotify is connected."
        )
        self.playlist_box.clear()
        self.playlist_box.addItem("Connect Spotify to load playlists")
        self._selected_track = None

    def _open_spotify_dashboard(self):
        if not QDesktopServices.openUrl(QUrl(SPOTIFY_DASHBOARD_URL)):
            self.connection_status.setText(
                "Could not open Spotify Developer Dashboard in your browser."
            )

    def showEvent(self, event):
        super().showEvent(event)
        if self._connected:
            self._poll_timer.start()
            self._progress_timer.start()

    def hideEvent(self, event):
        self._poll_timer.stop()
        self._progress_timer.stop()
        super().hideEvent(event)

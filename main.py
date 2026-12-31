import sys
import json
import webbrowser
import urllib.request
from pathlib import Path
from datetime import datetime

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QFrame, QSystemTrayIcon, QMenu,
    QStackedWidget, QScrollArea, QProgressBar, QCheckBox,
    QSpinBox, QLineEdit, QComboBox, QMessageBox, QSizePolicy,
    QGraphicsOpacityEffect, QFileDialog
)
from PySide6.QtCore import Qt, QTimer, QThread, Signal, QSettings, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QFont, QAction, QIcon


# ============================================================
# MY INS LMS - VERSION 12.0
# ============================================================
APP_VERSION = "15.0"
APP_DIR = Path(__file__).resolve().parent
APP_ICON = str(APP_DIR / "icons" / "ins_app_icon.ico")
PORTAL_URL = "https://www.ins.lk"
LINKS_FILE = APP_DIR / "class_links_debug.json"
RESOURCE_CONFIG_FILE = APP_DIR / "ins_resources_config.json"
RESOURCE_CACHE_FILE = APP_DIR / "ins_resources_cache.json"
HOLIDAY_CHECK_INTERVAL_MS = 30_000  # Check for newly posted holidays every 30 seconds

# Leave blank until you have an official release/update address.
# Example: a URL to a small JSON file maintained by the app owner.
UPDATE_INFO_URL = ""

SETTINGS = QSettings("MyINS", "MyINSLMS")

TIMETABLE = [
    ("Monday", "Civic Education", "Mrs. Deepthi Athapaththu", "5:30 PM", "6:30 PM"),
    ("Monday", "Buddhism", "Mr. Edwin Prasanna", "7:00 PM", "9:00 PM"),
    ("Tuesday", "History", "Mrs. Surangi Hettiarachchi", "6:00 PM", "7:30 PM"),
    ("Wednesday", "ICT", "Mr. Gihan Jayadewa", "8:20 PM", "9:20 PM"),
    ("Thursday", "Mathematics", "Mrs. Maheshi Atapattu", "6:00 PM", "8:00 PM"),
    ("Thursday", "Health", "Mrs. Sandali Madiwaka", "8:20 PM", "9:20 PM"),
    ("Friday", "Sinhala", "Mrs. Sagarika Dodantenna", "6:00 PM", "8:00 PM"),
    ("Friday", "Geography", "Mr. Dinupa Jayasingha", "8:20 PM", "9:20 PM"),
    ("Saturday", "Tamil", "Mrs. Anusha Shiwapriya", "5:30 PM", "6:30 PM"),
    ("Saturday", "Science", "Mrs. Yomesha Weerasingha", "7:30 PM", "9:30 PM"),
]

SUBJECT_TEACHERS = {
    "ICT": {"Mr. Gihan Jayadewa", "Mr. Sudath Batagalla"},
    "Mathematics": {"Mrs. Maheshi Atapattu"},
    "Science": {"Mrs. Yomesha Weerasingha"},
}

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def load_class_links():
    try:
        with LINKS_FILE.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return [], "class_links_debug.json was not found."
    except json.JSONDecodeError:
        return [], "class_links_debug.json contains invalid JSON."
    except OSError as exc:
        return [], f"Could not read class links: {exc}"

    if not isinstance(data, list):
        return [], "The class links file must contain a list."

    records = []
    for item in data:
        if not isinstance(item, dict):
            continue
        context = str(item.get("context", "")).strip()
        url = str(item.get("url", "")).strip()
        teacher = context.splitlines()[0].strip() if context else ""
        if teacher and url.startswith("https://zoom.us/"):
            records.append({
                "teacher": teacher,
                "url": url,
                "subject": str(item.get("subject", "")).strip()
            })
    return records, ""


class WebsiteChecker(QThread):
    result = Signal(bool)

    def run(self):
        try:
            request = urllib.request.Request(
                PORTAL_URL,
                headers={"User-Agent": f"My-INS-LMS/{APP_VERSION}"}
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                self.result.emit(response.status == 200)
        except Exception:
            self.result.emit(False)


class HolidayChecker(QThread):
    """Checks an authorised INS holiday feed without blocking the interface."""
    result = Signal(dict, str)

    def __init__(self, feed_url, parent=None):
        super().__init__(parent)
        self.feed_url = feed_url

    def run(self):
        if not self.feed_url:
            self.result.emit({}, "No authorised INS holiday-feed URL is configured.")
            return
        if not self.feed_url.startswith("https://"):
            self.result.emit({}, "The holiday feed must use HTTPS.")
            return
        try:
            request = urllib.request.Request(
                self.feed_url,
                headers={"User-Agent": f"My-INS-LMS/{APP_VERSION}", "Accept": "application/json"}
            )
            with urllib.request.urlopen(request, timeout=12) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if isinstance(payload, dict):
                items = payload.get("items", [])
            else:
                items = payload
            if not isinstance(items, list):
                raise ValueError("Holiday feed must be a JSON list or contain an 'items' list.")

            today = datetime.now().strftime("%Y-%m-%d")
            found = {}
            for item in items:
                if not isinstance(item, dict):
                    continue
                item_date = str(item.get("date", "")).strip()[:10]
                status = str(item.get("status", item.get("type", ""))).strip().casefold()
                title = str(item.get("title", "")).strip()
                message = str(item.get("message", "")).strip()
                is_holiday = status in {"holiday", "cancelled", "canceled", "no class", "no classes"} or "holiday" in title.casefold()
                if item_date == today and is_holiday:
                    found = {
                        "date": today,
                        "title": title or "Class Holiday",
                        "message": message or "Your scheduled class will not be hosted today."
                    }
                    break
            self.result.emit(found, "")
        except Exception as exc:
            self.result.emit({}, str(exc))


class TimetableApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"My INS LMS | Version {APP_VERSION}")
        self.setWindowIcon(QIcon(APP_ICON))
        self.resize(1180, 820)
        self.setMinimumSize(900, 650)

        self.checker = None
        self.holiday_checker = None
        self.notified_holidays = set()
        self.notified_classes = set()
        self.class_buttons = []
        self.opened_class_links = set()
        self.animations = []
        self.resource_widgets = {}
        self.resource_cache = self.load_resource_cache()
        self.dark_mode = SETTINGS.value("dark_mode", False, type=bool)
        self.reminders_enabled = SETTINGS.value("reminders_enabled", True, type=bool)
        self.reminder_minutes = SETTINGS.value("reminder_minutes", 10, type=int)
        self.reminder_sound = SETTINGS.value("reminder_sound", True, type=bool)

        self.build_ui()
        self.apply_theme()
        self.setup_tray()
        self.load_profile_fields()
        self.load_reminder_fields()

        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self.update_clock)
        self.clock_timer.start(1000)

        self.reminder_timer = QTimer(self)
        self.reminder_timer.timeout.connect(self.check_reminders)
        self.reminder_timer.start(15000)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh_dashboard)
        self.refresh_timer.start(30000)

        self.class_state_timer = QTimer(self)
        self.class_state_timer.timeout.connect(self.update_class_button_states)
        self.class_state_timer.start(1000)

        self.website_timer = QTimer(self)
        self.website_timer.timeout.connect(self.check_lms)
        self.website_timer.start(60000)

        # Check frequently so a newly published Holiday notice is picked up quickly.
        self.holiday_timer = QTimer(self)
        self.holiday_timer.timeout.connect(self.check_ins_holiday)
        self.holiday_timer.start(HOLIDAY_CHECK_INTERVAL_MS)

        self.update_clock()
        self.refresh_dashboard()
        self.check_reminders()
        self.check_lms()
        self.check_ins_holiday()

    # --------------------------- THEME ---------------------------
    def apply_theme(self):
        if self.dark_mode:
            bg = "#111827"
            panel = "#1f2937"
            card = "#273449"
            text = "#f3f4f6"
            muted = "#aab6c8"
            border = "#37465d"
            accent = "#818cf8"
            clock_bg = "#283454"
        else:
            bg = "#f3f5fc"
            panel = "#ffffff"
            card = "#f7f8ff"
            text = "#1c2541"
            muted = "#65708a"
            border = "#e0e5f0"
            accent = "#493de0"
            clock_bg = "#e8e6ff"

        self.palette_colors = {
            "bg": bg, "panel": panel, "card": card, "text": text,
            "muted": muted, "border": border, "accent": accent,
            "clock": clock_bg
        }
        self.setStyleSheet(f"""
            QMainWindow, QWidget {{ background: {bg}; color: {text}; font-family: 'Segoe UI'; }}
            QFrame#Sidebar {{ background: {panel}; border-right: 1px solid {border}; }}
            QFrame#Panel {{ background: {panel}; border: 1px solid {border}; border-radius: 15px; }}
            QFrame#ClassCard {{ background: {card}; border: 1px solid {border}; border-radius: 12px; }}
            QLabel#AppBrand {{ color: {accent}; font-size: 21px; font-weight: 800; }}
            QLabel#PageTitle {{ color: {accent}; font-size: 25px; font-weight: 800; }}
            QLabel#Section {{ color: {accent}; font-size: 16px; font-weight: 700; }}
            QLabel#Muted {{ color: {muted}; }}
            QLabel#Clock {{ background: {clock_bg}; color: {text}; padding: 16px; border-radius: 12px; font-size: 17px; font-weight: 700; }}
            QPushButton {{ background: #493de0; color: white; padding: 10px 13px; border: none; border-radius: 9px; font-weight: 700; }}
            QPushButton:hover {{ background: #3028b7; }}
            QPushButton:pressed {{ background: #211b91; padding-top: 12px; padding-bottom: 8px; }}
            QPushButton:disabled {{ background: #9ca3af; color: #f9fafb; }}
            QPushButton#NavButton {{ background: transparent; color: {text}; text-align: left; padding: 12px; border-radius: 9px; font-weight: 600; }}
            QPushButton#NavButton:hover {{ background: {card}; }}
            QPushButton#NavButton:checked {{ background: {clock_bg}; color: {accent}; }}
            QPushButton#Secondary {{ background: {card}; color: {text}; border: 1px solid {border}; }}
            QPushButton#Secondary:hover {{ border: 1px solid {accent}; }}
            QLineEdit, QSpinBox, QComboBox {{ background: {panel}; color: {text}; border: 1px solid {border}; border-radius: 8px; padding: 9px; min-height: 20px; }}
            QCheckBox {{ spacing: 9px; }}
            QProgressBar {{ background: {card}; border: none; border-radius: 4px; height: 6px; }}
            QProgressBar::chunk {{ background: {accent}; border-radius: 4px; }}
        """)
        if hasattr(self, "theme_button"):
            self.theme_button.setText("☀  Switch to Light Mode" if self.dark_mode else "☾  Switch to Dark Mode")

    def toggle_theme(self):
        self.dark_mode = not self.dark_mode
        SETTINGS.setValue("dark_mode", self.dark_mode)
        self.apply_theme()
        self.refresh_dashboard(animate=False)
        self.refresh_weekly_view()

    # --------------------------- UI HELPERS ---------------------------
    def make_panel(self, title=None):
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        if title:
            heading = QLabel(title)
            heading.setObjectName("Section")
            layout.addWidget(heading)
        return panel, layout

    def animate_widget(self, widget, delay=0):
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(360)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animations.append(animation)
        if delay:
            QTimer.singleShot(delay, animation.start)
        else:
            animation.start()
        animation.finished.connect(lambda a=animation: self.animations.remove(a) if a in self.animations else None)

    def make_page(self, title, subtitle):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(15)
        title_label = QLabel(title)
        title_label.setObjectName("PageTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("Muted")
        outer.addWidget(title_label)
        outer.addWidget(subtitle_label)
        return page, outer

    def add_scroll_page(self, page, layout):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(page)
        return scroll

    # --------------------------- BUILD UI ---------------------------
    def build_ui(self):
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(225)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 22, 16, 18)
        side.setSpacing(9)

        brand = QLabel("My INS LMS")
        brand.setObjectName("AppBrand")
        side.addWidget(brand)
        version = QLabel(f"STUDENT DESKTOP APP  •  v{APP_VERSION}")
        version.setObjectName("Muted")
        version.setStyleSheet("font-size: 9px; letter-spacing: 1px;")
        side.addWidget(version)
        side.addSpacing(22)

        self.nav_buttons = {}
        nav_items = [
            ("dashboard", "⌂   Dashboard"),
            ("weekly", "▦   Weekly Timetable"),
            ("recordings", "▶   Class Recordings"),
            ("notes", "▤   Notes"),
            ("reminders", "◷   Reminders"),
            ("profile", "☺   Student Profile"),
            ("settings", "⚙   Settings"),
        ]
        for key, label in nav_items:
            button = QPushButton(label)
            button.setObjectName("NavButton")
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, k=key: self.show_page(k))
            side.addWidget(button)
            self.nav_buttons[key] = button

        side.addStretch(1)
        self.sidebar_status = QLabel("●  Starting...")
        self.sidebar_status.setObjectName("Muted")
        side.addWidget(self.sidebar_status)
        root.addWidget(sidebar)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        self.pages = {}
        self.build_dashboard_page()
        self.build_weekly_page()
        self.build_recordings_page()
        self.build_notes_page()
        self.build_reminders_page()
        self.build_profile_page()
        self.build_settings_page()
        self.show_page("dashboard", animate=False)

    def show_page(self, key, animate=True):
        if key not in self.pages:
            return
        self.stack.setCurrentWidget(self.pages[key])
        for name, button in self.nav_buttons.items():
            button.setChecked(name == key)
        if animate:
            self.animate_widget(self.pages[key])
        if key == "weekly":
            self.refresh_weekly_view()

    # ---------------------- INS LEARNING RESOURCES ----------------------
    def load_resource_config(self):
        """Read optional official INS resource-feed URLs from a local config file."""
        default = {"recordings_feed_url": "", "tutes_feed_url": ""}
        try:
            if RESOURCE_CONFIG_FILE.exists():
                with RESOURCE_CONFIG_FILE.open("r", encoding="utf-8") as file:
                    data = json.load(file)
                if isinstance(data, dict):
                    default.update(data)
        except (OSError, json.JSONDecodeError):
            pass
        return default

    def load_resource_cache(self):
        try:
            with RESOURCE_CACHE_FILE.open("r", encoding="utf-8") as file:
                data = json.load(file)
            return data if isinstance(data, dict) else {"recordings": [], "tutes": []}
        except (OSError, json.JSONDecodeError):
            return {"recordings": [], "tutes": []}

    def save_resource_cache(self):
        try:
            with RESOURCE_CACHE_FILE.open("w", encoding="utf-8") as file:
                json.dump(self.resource_cache, file, ensure_ascii=False, indent=2)
        except OSError as exc:
            QMessageBox.warning(self, "Cache not saved", f"Could not save resource cache: {exc}")

    @staticmethod
    def normalise_resource_items(payload):
        """Accept either a JSON list or an object containing an 'items' list."""
        if isinstance(payload, dict):
            payload = payload.get("items", [])
        if not isinstance(payload, list):
            raise ValueError("The resource feed must be a JSON list or contain an 'items' list.")
        cleaned = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()
            subject = str(item.get("subject", "")).strip()
            url = str(item.get("url", "")).strip()
            date = str(item.get("date", "")).strip()
            if title and subject and url.startswith("https://"):
                cleaned.append({"title": title, "subject": subject, "date": date, "url": url})
        return cleaned

    def fetch_resource_feed(self, feed_url):
        if not feed_url:
            raise RuntimeError(
                "No official INS resource-feed URL is configured. The app cannot safely guess private INS page/API addresses. "
                "The resource pages and filters are ready, but live retrieval needs an authorised feed/API provided by INS."
            )
        if not feed_url.startswith("https://"):
            raise RuntimeError("For safety, resource-feed URLs must use HTTPS.")
        request = urllib.request.Request(
            feed_url,
            headers={"User-Agent": f"My-INS-LMS/{APP_VERSION}", "Accept": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return self.normalise_resource_items(payload)

    def make_resource_page(self, page_key, title, subtitle, kind):
        page, layout = self.make_page(title, subtitle)
        panel, box = self.make_panel("FILTER AND SEARCH")

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Subject"))
        subject_combo = QComboBox()
        subject_combo.addItem("All subjects")
        subject_combo.currentTextChanged.connect(lambda _=None, k=kind: self.render_resource_items(k))
        filter_row.addWidget(subject_combo, 2)

        date_combo = None
        if kind == "recordings":
            filter_row.addWidget(QLabel("Date"))
            date_combo = QComboBox()
            date_combo.addItem("All dates")
            date_combo.currentTextChanged.connect(lambda _=None: self.render_resource_items("recordings"))
            filter_row.addWidget(date_combo, 1)

        box.addLayout(filter_row)
        action_row = QHBoxLayout()
        refresh_button = QPushButton("↻  REFRESH")
        refresh_button.clicked.connect(lambda _=False, k=kind: self.refresh_resource_feed(k))
        action_row.addWidget(refresh_button)
        status = QLabel("Showing saved items. Press Refresh to check the configured live feed.")
        status.setWordWrap(True)
        status.setObjectName("Muted")
        action_row.addWidget(status, 1)
        box.addLayout(action_row)
        layout.addWidget(panel)

        list_panel, list_layout = self.make_panel("AVAILABLE " + ("RECORDINGS" if kind == "recordings" else "TUTES & MATERIALS"))
        content = QVBoxLayout()
        content.setSpacing(9)
        list_layout.addLayout(content)
        layout.addWidget(list_panel)
        layout.addStretch(1)

        scroll = self.add_scroll_page(page, layout)
        self.stack.addWidget(scroll)
        self.pages[page_key] = scroll

        self.resource_widgets[kind] = {
            "subject": subject_combo,
            "date": date_combo,
            "status": status,
            "content": content,
        }
        self.render_resource_items(kind)

    def build_recordings_page(self):
        self.make_resource_page(
            "recordings", "Class Recordings",
            "Choose a subject and date to find available recorded lessons. Recordings can be watched, not downloaded.",
            "recordings"
        )

    def build_notes_page(self):
        self.make_resource_page(
            "notes", "Tutes & Materials",
            "Choose a subject to view available lesson tutes and learning documents. Documents can be downloaded.",
            "tutes"
        )

    def refresh_resource_feed(self, kind):
        widgets = self.resource_widgets[kind]
        widgets["status"].setText("Refreshing from the configured official INS resource feed...")
        QApplication.processEvents()
        config = self.load_resource_config()
        feed_key = "recordings_feed_url" if kind == "recordings" else "tutes_feed_url"
        try:
            items = self.fetch_resource_feed(str(config.get(feed_key, "")).strip())
            self.resource_cache[kind] = items
            self.save_resource_cache()
            widgets["status"].setText(f"Updated successfully: {len(items)} item(s) received.")
            self.update_resource_filters(kind)
            self.render_resource_items(kind)
        except Exception as exc:
            saved = self.resource_cache.get(kind, [])
            widgets["status"].setText(f"Live refresh unavailable: {exc}  Saved items: {len(saved)}.")
            self.update_resource_filters(kind)
            self.render_resource_items(kind)

    def update_resource_filters(self, kind):
        widgets = self.resource_widgets[kind]
        items = self.resource_cache.get(kind, [])
        subjects = sorted({item.get("subject", "") for item in items if item.get("subject")})
        combo = widgets["subject"]
        current = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("All subjects")
        combo.addItems(subjects)
        if current in ["All subjects"] + subjects:
            combo.setCurrentText(current)
        combo.blockSignals(False)

        if kind == "recordings":
            dates = sorted({item.get("date", "") for item in items if item.get("date")}, reverse=True)
            date_combo = widgets["date"]
            current_date = date_combo.currentText()
            date_combo.blockSignals(True)
            date_combo.clear()
            date_combo.addItem("All dates")
            date_combo.addItems(dates)
            if current_date in ["All dates"] + dates:
                date_combo.setCurrentText(current_date)
            date_combo.blockSignals(False)

    def render_resource_items(self, kind):
        if not hasattr(self, "resource_widgets") or kind not in self.resource_widgets:
            return
        widgets = self.resource_widgets[kind]
        target = widgets["content"]
        self.clear_layout(target)
        subject = widgets["subject"].currentText()
        date = widgets["date"].currentText() if kind == "recordings" else "All dates"
        items = list(self.resource_cache.get(kind, []))
        if subject != "All subjects":
            items = [item for item in items if item.get("subject", "") == subject]
        if kind == "recordings" and date != "All dates":
            items = [item for item in items if item.get("date", "") == date]

        if not items:
            empty = QLabel("No matching items are saved. Press Refresh to retrieve the latest items when an authorised INS feed is configured.")
            empty.setWordWrap(True)
            empty.setObjectName("Muted")
            target.addWidget(empty)
            return

        for item in items:
            card = QFrame()
            card.setObjectName("ClassCard")
            row = QHBoxLayout(card)
            info = QVBoxLayout()
            title_label = QLabel(item.get("title", "Untitled"))
            title_label.setWordWrap(True)
            title_label.setStyleSheet("font-weight: 700;")
            detail = item.get("subject", "")
            if item.get("date"):
                detail += "  •  " + item.get("date", "")
            detail_label = QLabel(detail)
            detail_label.setObjectName("Muted")
            detail_label.setWordWrap(True)
            info.addWidget(title_label)
            info.addWidget(detail_label)
            row.addLayout(info, 1)
            if kind == "recordings":
                action = QPushButton("WATCH")
                action.clicked.connect(lambda _=False, url=item["url"]: webbrowser.open(url))
            else:
                action = QPushButton("DOWNLOAD")
                action.clicked.connect(lambda _=False, record=item: self.download_tute(record))
            row.addWidget(action)
            target.addWidget(card)

    def download_tute(self, item):
        url = str(item.get("url", ""))
        if not url.startswith("https://"):
            QMessageBox.warning(self, "Invalid download", "Only HTTPS document links are allowed.")
            return
        suggested = Path(item.get("title", "tute")).name
        if not Path(suggested).suffix:
            suggested += ".pdf"
        destination, _ = QFileDialog.getSaveFileName(
            self, "Save Tute or Material", str(Path.home() / "Downloads" / suggested),
            "Documents (*.pdf *.doc *.docx *.ppt *.pptx *.xls *.xlsx);;All files (*)"
        )
        if not destination:
            return
        try:
            request = urllib.request.Request(url, headers={"User-Agent": f"My-INS-LMS/{APP_VERSION}"})
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
            with open(destination, "wb") as file:
                file.write(data)
            QMessageBox.information(self, "Download complete", f"Saved to:\n{destination}")
        except Exception as exc:
            QMessageBox.warning(self, "Download failed", f"Could not download this document: {exc}")

    def build_dashboard_page(self):
        page, layout = self.make_page("Welcome to My INS LMS", "Your classes, reminders and learning links — all in one place.")

        self.profile_welcome = QLabel("Welcome back!")
        self.profile_welcome.setObjectName("Section")
        layout.addWidget(self.profile_welcome)

        self.clock = QLabel()
        self.clock.setObjectName("Clock")
        layout.addWidget(self.clock)

        self.loading_bar = QProgressBar()
        self.loading_bar.setRange(0, 0)
        self.loading_bar.setTextVisible(False)
        self.loading_bar.hide()
        layout.addWidget(self.loading_bar)

        upcoming_panel, upcoming_layout = self.make_panel("UP NEXT")
        self.upcoming_label = QLabel("Checking your upcoming classes...")
        self.upcoming_label.setWordWrap(True)
        upcoming_layout.addWidget(self.upcoming_label)
        layout.addWidget(upcoming_panel)

        classes_panel, classes_layout = self.make_panel("MY CLASSES TODAY")
        top_row = QHBoxLayout()
        top_row.addStretch(1)
        refresh_button = QPushButton("↻  Refresh")
        refresh_button.setObjectName("Secondary")
        refresh_button.clicked.connect(self.refresh_dashboard)
        top_row.addWidget(refresh_button)
        classes_layout.addLayout(top_row)

        self.classes_content = QVBoxLayout()
        self.classes_content.setSpacing(12)
        classes_layout.addLayout(self.classes_content)
        layout.addWidget(classes_panel)

        lms_panel, lms_layout = self.make_panel("INS LMS CONNECTION")
        self.lms_status = QLabel("Checking INS website...")
        self.lms_status.setWordWrap(True)
        lms_layout.addWidget(self.lms_status)
        self.last_check = QLabel("Last check: Not checked")
        self.last_check.setObjectName("Muted")
        lms_layout.addWidget(self.last_check)
        actions = QHBoxLayout()
        check_button = QPushButton("CHECK CONNECTION")
        check_button.clicked.connect(self.check_lms)
        portal_button = QPushButton("OPEN INS PORTAL")
        portal_button.clicked.connect(lambda: webbrowser.open(PORTAL_URL))
        actions.addWidget(check_button)
        actions.addWidget(portal_button)
        lms_layout.addLayout(actions)
        layout.addWidget(lms_panel)

        footer = QLabel(f"My INS LMS  •  Version {APP_VERSION}  •  Timetable and Zoom link dashboard")
        footer.setObjectName("Muted")
        footer.setAlignment(Qt.AlignCenter)
        layout.addWidget(footer)

        scroll = self.add_scroll_page(page, layout)
        self.stack.addWidget(scroll)
        self.pages["dashboard"] = scroll

    def build_weekly_page(self):
        page, layout = self.make_page("Weekly Timetable", "Your regular weekly class schedule.")
        self.weekly_content = QVBoxLayout()
        self.weekly_content.setSpacing(12)
        layout.addLayout(self.weekly_content)
        layout.addStretch(1)
        scroll = self.add_scroll_page(page, layout)
        self.stack.addWidget(scroll)
        self.pages["weekly"] = scroll

    def build_reminders_page(self):
        page, layout = self.make_page("Reminder Settings", "Choose how My INS LMS reminds you before a class.")
        panel, box = self.make_panel("CLASS NOTIFICATIONS")
        self.reminders_checkbox = QCheckBox("Enable class reminders")
        box.addWidget(self.reminders_checkbox)
        row = QHBoxLayout()
        row.addWidget(QLabel("Remind me before class:"))
        self.reminder_spin = QSpinBox()
        self.reminder_spin.setRange(1, 120)
        self.reminder_spin.setSuffix(" minutes")
        row.addWidget(self.reminder_spin)
        row.addStretch(1)
        box.addLayout(row)
        self.sound_checkbox = QCheckBox("Play a short notification sound")
        box.addWidget(self.sound_checkbox)
        save = QPushButton("SAVE REMINDER SETTINGS")
        save.clicked.connect(self.save_reminder_settings)
        box.addWidget(save)
        note = QLabel("Reminders appear while the app is running, including when it is minimised to the system tray. Windows notification settings must allow notifications.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        box.addWidget(note)
        layout.addWidget(panel)
        layout.addStretch(1)
        scroll = self.add_scroll_page(page, layout)
        self.stack.addWidget(scroll)
        self.pages["reminders"] = scroll

    def build_profile_page(self):
        page, layout = self.make_page("Student Profile", "Save your display details on this computer.")
        panel, box = self.make_panel("MY DETAILS")
        box.addWidget(QLabel("Student name"))
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Enter your name")
        box.addWidget(self.name_input)
        box.addWidget(QLabel("School"))
        self.school_input = QLineEdit()
        self.school_input.setPlaceholderText("Enter your school")
        box.addWidget(self.school_input)
        box.addWidget(QLabel("Grade / class"))
        self.grade_input = QLineEdit()
        self.grade_input.setPlaceholderText("For example: Grade 7")
        box.addWidget(self.grade_input)
        save = QPushButton("SAVE PROFILE")
        save.clicked.connect(self.save_profile)
        box.addWidget(save)
        info = QLabel("These details are stored locally in Windows application settings. They are not sent to the INS website.")
        info.setWordWrap(True)
        info.setObjectName("Muted")
        box.addWidget(info)
        layout.addWidget(panel)
        layout.addStretch(1)
        scroll = self.add_scroll_page(page, layout)
        self.stack.addWidget(scroll)
        self.pages["profile"] = scroll

    def build_settings_page(self):
        page, layout = self.make_page("Settings", "Personalise the look and check the app's version information.")
        appearance_panel, appearance_layout = self.make_panel("APPEARANCE")
        self.theme_button = QPushButton("☾  Switch to Dark Mode")
        self.theme_button.clicked.connect(self.toggle_theme)
        appearance_layout.addWidget(self.theme_button)
        layout.addWidget(appearance_panel)

        update_panel, update_layout = self.make_panel("APP UPDATES")
        update_text = QLabel(f"Installed version: {APP_VERSION}\nUpdate checking needs an official release information URL.")
        update_text.setWordWrap(True)
        update_layout.addWidget(update_text)
        update_button = QPushButton("CHECK FOR UPDATES")
        update_button.clicked.connect(self.check_for_updates)
        update_layout.addWidget(update_button)
        self.update_status = QLabel("No update source has been configured yet.")
        self.update_status.setObjectName("Muted")
        self.update_status.setWordWrap(True)
        update_layout.addWidget(self.update_status)
        layout.addWidget(update_panel)

        about_panel, about_layout = self.make_panel("ABOUT MY INS LMS")
        about_label = QLabel("My INS LMS is a helper desktop app. It reads class links from class_links_debug.json and opens Zoom links. The green meeting state means the Zoom link was opened; it does not confirm that Zoom admitted you to the meeting. The LMS panel checks website reachability only. Class recordings and tutes use optional authorised JSON feeds configured in ins_resources_config.json; the app does not bypass INS sign-in or guess private API addresses.")
        about_label.setWordWrap(True)
        about_layout.addWidget(about_label)
        layout.addWidget(about_panel)
        layout.addStretch(1)
        scroll = self.add_scroll_page(page, layout)
        self.stack.addWidget(scroll)
        self.pages["settings"] = scroll

    # --------------------------- PROFILE / SETTINGS ---------------------------
    def load_profile_fields(self):
        name = SETTINGS.value("student_name", "", type=str)
        school = SETTINGS.value("school", "", type=str)
        grade = SETTINGS.value("grade", "", type=str)
        self.name_input.setText(name)
        self.school_input.setText(school)
        self.grade_input.setText(grade)
        self.update_welcome()

    def save_profile(self):
        SETTINGS.setValue("student_name", self.name_input.text().strip())
        SETTINGS.setValue("school", self.school_input.text().strip())
        SETTINGS.setValue("grade", self.grade_input.text().strip())
        self.update_welcome()
        QMessageBox.information(self, "Profile saved", "Your student profile has been saved on this computer.")

    def update_welcome(self):
        name = SETTINGS.value("student_name", "", type=str).strip()
        self.profile_welcome.setText(f"Welcome back, {name}!" if name else "Welcome back!")

    def load_reminder_fields(self):
        self.reminders_checkbox.setChecked(self.reminders_enabled)
        self.reminder_spin.setValue(max(1, min(120, self.reminder_minutes)))
        self.sound_checkbox.setChecked(self.reminder_sound)

    def save_reminder_settings(self):
        self.reminders_enabled = self.reminders_checkbox.isChecked()
        self.reminder_minutes = self.reminder_spin.value()
        self.reminder_sound = self.sound_checkbox.isChecked()
        SETTINGS.setValue("reminders_enabled", self.reminders_enabled)
        SETTINGS.setValue("reminder_minutes", self.reminder_minutes)
        SETTINGS.setValue("reminder_sound", self.reminder_sound)
        QMessageBox.information(self, "Settings saved", "Your reminder preferences have been saved.")
        self.check_reminders()

    def check_for_updates(self):
        if not UPDATE_INFO_URL:
            self.update_status.setText("Update checking is ready to be connected, but no official update address has been configured. The app will not download or install anything from an unknown source.")
            return
        self.update_status.setText("Checking for updates...")
        try:
            request = urllib.request.Request(UPDATE_INFO_URL, headers={"User-Agent": f"My-INS-LMS/{APP_VERSION}"})
            with urllib.request.urlopen(request, timeout=10) as response:
                info = json.loads(response.read().decode("utf-8"))
            latest = str(info.get("version", "")).strip()
            if latest and latest != APP_VERSION:
                self.update_status.setText(f"A release labelled version {latest} is available. Visit the official release page to review it.")
                release_url = str(info.get("url", "")).strip()
                if release_url.startswith("https://"):
                    webbrowser.open(release_url)
            else:
                self.update_status.setText("You are using the latest listed version.")
        except Exception as exc:
            self.update_status.setText(f"Could not check for updates: {exc}")

    # --------------------------- TIMETABLE / DASHBOARD ---------------------------
    def clear_layout(self, target_layout):
        while target_layout.count():
            item = target_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    def matching_links_for_subject(self, subject, scheduled_teacher, records):
        allowed_teachers = SUBJECT_TEACHERS.get(subject, {scheduled_teacher})
        matches = []
        allowed = {name.casefold() for name in allowed_teachers}
        for record in records:
            record_subject = record.get("subject", "")
            teacher_name = record.get("teacher", "")
            if record_subject and record_subject.casefold() != subject.casefold():
                continue
            if teacher_name.casefold() in allowed:
                matches.append(record)
        return matches

    def refresh_dashboard(self, animate=True):
        if not hasattr(self, "classes_content"):
            return
        self.loading_bar.show()
        QApplication.processEvents()
        self.clear_layout(self.classes_content)
        self.class_buttons.clear()
        records, link_file_error = load_class_links()
        today = datetime.now().strftime("%A")
        todays_classes = [item for item in TIMETABLE if item[0] == today]

        if not todays_classes:
            empty = QLabel("No classes scheduled for today. Enjoy your free time!")
            empty.setObjectName("Muted")
            self.classes_content.addWidget(empty)
        else:
            for index, (day, subject, teacher, start, end) in enumerate(todays_classes):
                card = QFrame()
                card.setObjectName("ClassCard")
                card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                card.setMinimumWidth(0)
                card_layout = QVBoxLayout(card)
                card_layout.setContentsMargins(15, 13, 15, 13)
                card_layout.setSpacing(7)

                subject_label = QLabel(subject)
                subject_label.setFont(QFont("Segoe UI", 13, QFont.Bold))
                subject_label.setWordWrap(True)
                subject_label.setMinimumWidth(0)
                subject_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

                teacher_label = QLabel(f"Scheduled teacher: {teacher}")
                teacher_label.setObjectName("Muted")
                teacher_label.setWordWrap(True)
                teacher_label.setMinimumWidth(0)
                teacher_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

                time_label = QLabel(f"{start}  –  {end}")
                time_label.setObjectName("Muted")
                time_label.setWordWrap(True)
                time_label.setMinimumWidth(0)

                card_layout.addWidget(subject_label)
                card_layout.addWidget(teacher_label)
                card_layout.addWidget(time_label)

                matching = self.matching_links_for_subject(subject, teacher, records)
                if matching:
                    end_time = datetime.strptime(end, "%I:%M %p").time()
                    class_end = datetime.combine(datetime.now().date(), end_time)
                    for record in matching:
                        join_button = QPushButton()
                        join_button.setProperty("class_end", class_end.isoformat())
                        join_button.setProperty("class_url", record["url"])
                        join_button.setProperty("teacher_name", record["teacher"])
                        join_button.clicked.connect(
                            lambda checked=False, url=record["url"], button=join_button: self.open_class_link(url, button)
                        )
                        card_layout.addWidget(join_button)
                        self.class_buttons.append(join_button)
                        self.update_one_class_button(join_button)
                else:
                    missing = QPushButton("ZOOM LINK NOT AVAILABLE")
                    missing.setEnabled(False)
                    card_layout.addWidget(missing)
                    self.class_buttons.append(missing)

                self.classes_content.addWidget(card)
                if animate:
                    self.animate_widget(card, min(index * 65, 390))

        if link_file_error:
            notice = QLabel(link_file_error)
            notice.setWordWrap(True)
            notice.setStyleSheet("color: #b45309; padding: 4px;")
            self.classes_content.addWidget(notice)

        self.update_class_button_states()
        self.update_upcoming_class()
        QTimer.singleShot(250, self.loading_bar.hide)

    def update_upcoming_class(self):
        now = datetime.now()
        candidates = []
        for day, subject, teacher, start, end in TIMETABLE:
            start_time = datetime.strptime(start, "%I:%M %p").time()
            day_offset = (DAYS.index(day) - now.weekday()) % 7
            class_date = now.date()
            from datetime import timedelta
            class_date += timedelta(days=day_offset)
            start_dt = datetime.combine(class_date, start_time)
            if start_dt <= now:
                class_date += timedelta(days=7)
                start_dt = datetime.combine(class_date, start_time)
            candidates.append((start_dt, subject, teacher, start, day))
        if candidates:
            start_dt, subject, teacher, start, day = min(candidates, key=lambda item: item[0])
            label_day = "Today" if start_dt.date() == now.date() else start_dt.strftime("%A, %d %B")
            self.upcoming_label.setText(f"{subject}  •  {teacher}\n{label_day} at {start}  •  Starts {self.time_until(start_dt)}")

    @staticmethod
    def time_until(target):
        seconds = max(0, int((target - datetime.now()).total_seconds()))
        days, remainder = divmod(seconds, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes = remainder // 60
        parts = []
        if days:
            parts.append(f"{days}d")
        if hours:
            parts.append(f"{hours}h")
        parts.append(f"{minutes}m")
        return "in " + " ".join(parts)

    def refresh_weekly_view(self):
        if not hasattr(self, "weekly_content"):
            return
        self.clear_layout(self.weekly_content)
        today = datetime.now().strftime("%A")
        for day in DAYS:
            classes = [item for item in TIMETABLE if item[0] == day]
            panel, panel_layout = self.make_panel(f"{day.upper()}  {'• TODAY' if day == today else ''}")
            if not classes:
                empty = QLabel("No scheduled classes")
                empty.setObjectName("Muted")
                panel_layout.addWidget(empty)
            for _, subject, teacher, start, end in classes:
                row = QFrame()
                row.setObjectName("ClassCard")
                row_layout = QVBoxLayout(row)
                row_layout.setContentsMargins(12, 9, 12, 9)
                # Allow long subject and teacher names to wrap instead of being clipped.
                # The cards expand to the available width inside the scrollable page.
                row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                row.setMinimumWidth(0)

                subject_label = QLabel(subject)
                subject_label.setFont(QFont("Segoe UI", 11, QFont.Bold))
                subject_label.setWordWrap(True)
                subject_label.setMinimumWidth(0)
                subject_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

                details = QLabel(f"{teacher}\n{start} – {end}")
                details.setObjectName("Muted")
                details.setWordWrap(True)
                details.setMinimumWidth(0)
                details.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

                row_layout.addWidget(subject_label)
                row_layout.addWidget(details)
                panel_layout.addWidget(row)
            self.weekly_content.addWidget(panel)
        self.weekly_content.addStretch(1)

    # --------------------------- JOIN BUTTONS ---------------------------
    def set_class_button_style(self, button, state):
        if state == "ended":
            button.setText("CLASS ENDED")
            button.setStyleSheet("QPushButton { background: #9ca3af; color: white; padding: 10px; border: none; border-radius: 8px; font-weight: bold; }")
            button.setEnabled(False)
        elif state == "inside":
            button.setText("✓  INSIDE THE MEETING")
            button.setStyleSheet("QPushButton { background: #15803d; color: white; padding: 10px; border: none; border-radius: 8px; font-weight: bold; }")
            button.setEnabled(False)
        elif button.property("class_url"):
            teacher = button.property("teacher_name") or "CLASS"
            button.setText("JOIN  –  " + teacher)
            button.setStyleSheet("QPushButton { background: #2563eb; color: white; padding: 10px; border: none; border-radius: 8px; font-weight: bold; } QPushButton:hover { background: #1d4ed8; }")
            button.setEnabled(True)

    def update_one_class_button(self, button):
        end_value = button.property("class_end")
        url = button.property("class_url")
        if not end_value or not url:
            return
        class_end = datetime.fromisoformat(end_value)
        if datetime.now() >= class_end:
            self.set_class_button_style(button, "ended")
        elif url in self.opened_class_links:
            self.set_class_button_style(button, "inside")
        else:
            self.set_class_button_style(button, "join")

    def update_class_button_states(self):
        for button in self.class_buttons:
            self.update_one_class_button(button)

    def open_class_link(self, url, button):
        try:
            opened = webbrowser.open(url)
        except Exception:
            opened = False
        if opened:
            self.opened_class_links.add(url)
            self.update_one_class_button(button)
        else:
            button.setText("COULD NOT OPEN - TRY AGAIN")

    # --------------------------- CLOCK / REMINDERS ---------------------------
    def update_clock(self):
        if hasattr(self, "clock"):
            self.clock.setText(datetime.now().strftime("%A, %d %B %Y\n%I:%M:%S %p"))
        self.update_upcoming_class()

    def check_reminders(self):
        if not self.reminders_enabled:
            return
        now = datetime.now()
        today = now.strftime("%A")
        for day, subject, teacher, start, end in TIMETABLE:
            if day != today:
                continue
            start_time = datetime.strptime(start, "%I:%M %p").time()
            class_start = datetime.combine(now.date(), start_time)
            remaining = (class_start - now).total_seconds()
            key = (now.strftime("%Y-%m-%d"), subject)
            window_seconds = self.reminder_minutes * 60
            if 0 < remaining <= window_seconds and key not in self.notified_classes:
                minutes = max(1, int((remaining + 59) // 60))
                message = f"{subject} starts in about {minutes} minute(s).\nTeacher: {teacher}"
                if QSystemTrayIcon.isSystemTrayAvailable():
                    self.tray.show()
                    self.tray.showMessage(
                        "Class Starting Soon!", message,
                        QSystemTrayIcon.MessageIcon.Information, 10000
                    )
                else:
                    QApplication.alert(self, 0)
                    QMessageBox.information(self, "Class Starting Soon", message)
                if self.reminder_sound:
                    QApplication.beep()
                self.notified_classes.add(key)

    # --------------------------- INS HOLIDAY NOTIFICATIONS ---------------------------
    def check_ins_holiday(self):
        """Poll the configured authorised feed; never guess private INS endpoints."""
        if self.holiday_checker and self.holiday_checker.isRunning():
            return
        config = self.load_resource_config()
        feed_url = str(config.get("holidays_feed_url", "")).strip()
        self.holiday_checker = HolidayChecker(feed_url, self)
        self.holiday_checker.result.connect(self.handle_holiday_result)
        self.holiday_checker.start()

    def handle_holiday_result(self, holiday, error):
        if error or not holiday:
            # Missing feed or temporary network errors are not treated as holidays.
            return
        today = holiday.get("date", datetime.now().strftime("%Y-%m-%d"))
        key = f"{today}:{holiday.get('title', 'Holiday')}"
        if key in self.notified_holidays:
            return
        self.notified_holidays.add(key)
        title = holiday.get("title", "Class Holiday")
        message = holiday.get("message", "Your scheduled class will not be hosted today.")
        full_message = f"{title}\n{message}"

        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
            self.tray.showMessage(
                "CLASS WILL NOT BE HOSTED",
                full_message,
                QSystemTrayIcon.MessageIcon.Warning,
                15000
            )

        # Orange in-app notification, shown once for each holiday notice.
        notice = QMessageBox(self)
        notice.setWindowTitle("Class Holiday")
        notice.setIcon(QMessageBox.Warning)
        notice.setText("CLASS WILL NOT BE HOSTED")
        notice.setInformativeText(full_message)
        notice.setStandardButtons(QMessageBox.Ok)
        notice.setStyleSheet("""
            QMessageBox { background: #fff7ed; }
            QLabel { color: #9a3412; font-size: 13px; }
            QLabel#qt_msgbox_label { color: #c2410c; font-size: 17px; font-weight: bold; }
            QPushButton { background: #f97316; color: white; min-width: 85px; padding: 8px 16px; border-radius: 7px; font-weight: bold; }
            QPushButton:hover { background: #ea580c; }
        """)
        notice.setWindowModality(Qt.NonModal)
        notice.setAttribute(Qt.WA_DeleteOnClose, True)
        notice.show()
        self.holiday_notice = notice
        if self.reminder_sound:
            QApplication.beep()

    # --------------------------- LMS CHECK ---------------------------
    def check_lms(self):
        if self.checker and self.checker.isRunning():
            return
        self.lms_status.setText("Checking INS website...")
        self.checker = WebsiteChecker()
        self.checker.result.connect(self.show_lms_result)
        self.checker.start()

    def show_lms_result(self, connected):
        if connected:
            self.lms_status.setText("●  INS website: ONLINE\nStudent portal API: Not connected.")
            self.lms_status.setStyleSheet("color: #16834a; font-weight: bold;")
            self.sidebar_status.setText("●  INS website reachable")
            self.sidebar_status.setStyleSheet("color: #16834a;")
        else:
            self.lms_status.setText("●  INS website could not be reached. Check your internet connection.")
            self.lms_status.setStyleSheet("color: #c0392b; font-weight: bold;")
            self.sidebar_status.setText("●  Website unavailable")
            self.sidebar_status.setStyleSheet("color: #c0392b;")
        self.last_check.setText("Last check: " + datetime.now().strftime("%I:%M:%S %p"))

    # --------------------------- SYSTEM TRAY ---------------------------
    def setup_tray(self):
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(QIcon(APP_ICON))
        self.tray.setToolTip("My INS LMS")
        menu = QMenu()
        show_action = QAction("Open Dashboard", self)
        show_action.triggered.connect(self.show_dashboard)
        menu.addAction(show_action)
        exit_action = QAction("Exit Completely", self)
        exit_action.triggered.connect(self.exit_app)
        menu.addAction(exit_action)
        self.tray.setContextMenu(menu)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def show_dashboard(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.show_page("dashboard")

    def exit_app(self):
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event):
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setOrganizationName("MyINS")
    app.setApplicationName("MyINSLMS")
    app.setWindowIcon(QIcon(APP_ICON))
    app.setQuitOnLastWindowClosed(False)
    window = TimetableApp()
    window.show()
    sys.exit(app.exec())

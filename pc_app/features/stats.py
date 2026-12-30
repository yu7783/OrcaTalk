"""Talk statistics and the year in review."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pc_app.features.charts import Bar, HeatMap, Point, RankedBars, StackedColumns
from pc_app.features.common import BusyRunner, hint_label
from pc_app.theme import ACCENT_DARK, ACCENT_SOFT, BORDER_SUBTLE, DIALOG_COMMON_QSS, TEXT_STRONG, TEXT_SUB

if TYPE_CHECKING:
    from pc_app.main_window import OrcaMainWindow

DAYS = "月火水木金土日"
PERIODS = ((30, "直近30日"), (90, "直近90日"), (365, "直近1年"), (None, "すべての期間"))
_NOTE = (
    "1回の返信が複数の吹き出しに分かれることがあるので、吹き出しの数で数えています。"
    "「話しかけた」は、3時間以上あいた後の最初の発言です。履歴をリセットした分は数えられません。"
)


def point_label(iso: str, unit: str) -> str:
    d = date.fromisoformat(iso)
    if unit == "month":
        return f"{d.year}年{d.month}月"
    if unit == "week":
        end = d + timedelta(days=6)
        return f"{d.year}/{d.month}/{d.day}〜{end.month}/{end.day}"
    return f"{d.year}/{d.month}/{d.day}（{DAYS[d.weekday()]}）"


def axis_label(iso: str, unit: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.year}/{d.month}" if unit == "month" else f"{d.month}/{d.day}"


def _label(text: str, css: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(f"background: transparent; border: none; {css}")
    return label


def _card(object_name: str = "statCard") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName(object_name)
    frame.setStyleSheet(
        f"#{object_name} {{ background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 12px; }}"
    )
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(14, 10, 14, 12)
    return frame, lay


def _tiles(items: Sequence[tuple[str, str, str]]) -> QWidget:
    box = QWidget()
    grid = QGridLayout(box)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(8)
    for i, (title, value, note) in enumerate(items):
        frame, lay = _card()
        lay.setSpacing(1)
        lay.addWidget(_label(title, f"color: {TEXT_SUB}; font-size: 11.5px;"))
        lay.addWidget(_label(value, f"color: {TEXT_STRONG}; font-size: 22px; font-weight: 700;"))
        lay.addWidget(_label(note, f"color: {TEXT_SUB}; font-size: 11px;"))
        grid.addWidget(frame, 0, i)
        grid.setColumnStretch(i, 1)
    return box


def _table(head: Sequence[str], rows: Sequence[Sequence[Any]]) -> QTableWidget:
    table = QTableWidget(len(rows), len(head))
    table.setHorizontalHeaderLabels(list(head))
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem(f"{value:,}" if isinstance(value, int) else value)
            if c:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(r, c, item)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.setFixedHeight(min(240, 34 + 30 * len(rows)))
    return table


def _chart_card(
    title: str, chart: QWidget, head: Sequence[str] = (), rows: Sequence[Sequence[Any]] = ()
) -> QFrame:
    """A titled chart with the same numbers as a table that opens on demand."""
    frame, lay = _card()
    lay.setSpacing(10)
    top = QHBoxLayout()
    top.addWidget(_label(title, f"color: {TEXT_STRONG}; font-size: 13px; font-weight: 800;"))
    top.addStretch(1)
    lay.addLayout(top)
    lay.addWidget(chart)
    if rows:
        toggle = QPushButton("表で見る")
        toggle.setCheckable(True)
        toggle.setStyleSheet(
            f"QPushButton {{ border: none; background: transparent; color: {ACCENT_DARK}; font-size: 11.5px; padding: 2px; }}"
        )
        top.addWidget(toggle)
        table = _table(head, rows)
        table.hide()
        toggle.toggled.connect(table.setVisible)
        lay.addWidget(table)
    return frame


def _initiative(c: dict[str, Any]) -> tuple[str, str, str]:
    total = c["user"] + c["assistant"]
    rate = f"{round(c['assistant'] / total * 100)}%" if total else "–"
    return "キャラから話しかけた", rate, f"会話{total:,}回のうち{c['assistant']:,}回"


def _timeline(title: str, points: list[dict[str, Any]], unit: str, months_only: bool = False) -> QFrame:
    every = 1 if months_only else max(1, -(-len(points) // 10))
    columns = [
        Point(
            point_label(p["start"], unit),
            f"{i + 1}月" if months_only else "" if i % every else axis_label(p["start"], unit),
            (p["user"], p["assistant"]),
        )
        for i, p in enumerate(points)
    ]
    rows = [(c.label, *c.values) for c in columns]
    chart = StackedColumns(columns, ("自分", "キャラ"), title)
    return _chart_card(title, chart, ("期間", "自分", "キャラ"), rows)


def _ranking(title: str, items: list[dict[str, Any]]) -> QFrame:
    bars = [
        Bar(r["name"], r["messages"], f"{r['name']}\n{r['messages']:,} 吹き出し / {r['chars']:,} 文字")
        for r in items
    ]
    rows = [(r["name"], r["messages"], r["chars"]) for r in items]
    return _chart_card(title, RankedBars(bars, title), ("キャラ", "吹き出し", "文字"), rows)


def overview_widgets(data: dict[str, Any]) -> list[QWidget]:
    user, assistant = data["totals"]["user"], data["totals"]["assistant"]
    if not user["messages"] and not assistant["messages"]:
        return [hint_label("この期間のトークはまだありません。")]
    unit = data["series"]["unit"]
    unit_name = {"day": "日ごと", "week": "週ごと", "month": "月ごと"}[unit]
    return [
        _tiles(
            [
                ("話した日", f"{data['days_talked']:,}日", "自分が発言した日"),
                ("いま連続", f"{data['streak']['current']:,}日", f"最長 {data['streak']['longest']:,}日"),
                ("自分の吹き出し", f"{user['messages']:,}", f"{user['chars']:,}文字"),
                ("キャラの吹き出し", f"{assistant['messages']:,}", f"{assistant['chars']:,}文字"),
                _initiative(data["conversations"]),
            ]
        ),
        _timeline(f"吹き出し数（{unit_name}）", data["series"]["points"], unit),
        _chart_card(
            "よく話す曜日と時間",
            HeatMap(data["heat"], DAYS, "曜日と時間帯ごとの吹き出し数"),
            ("曜日", *(f"{h}時" for h in range(24))),
            [(DAYS[d], *row) for d, row in enumerate(data["heat"])],
        ),
        _ranking("キャラ別の吹き出し数", data["ranking"]),
    ]


def year_widgets(data: dict[str, Any]) -> list[QWidget]:
    user, assistant = data["totals"]["user"]["messages"], data["totals"]["assistant"]["messages"]
    if not user + assistant:
        return [hint_label(f"{data['year']}年のトークはありません。")]
    hero = QFrame()
    hero.setObjectName("statHero")
    hero.setStyleSheet(f"#statHero {{ background: {ACCENT_SOFT}; border: none; border-radius: 14px; }}")
    lay = QVBoxLayout(hero)
    lay.setContentsMargins(16, 14, 16, 14)
    for text, css in (
        (f"{data['year']}年にかわした吹き出し", f"color: {TEXT_SUB}; font-size: 12.5px;"),
        (f"{user + assistant:,}", f"color: {TEXT_STRONG}; font-size: 48px; font-weight: 700;"),
        (f"自分 {user:,} / キャラ {assistant:,}", f"color: {TEXT_SUB}; font-size: 12px;"),
    ):
        lay.addWidget(_label(text, css), alignment=Qt.AlignmentFlag.AlignHCenter)
    busiest = date.fromisoformat(data["busiest_day"]["date"])
    return [
        hero,
        _tiles(
            [
                ("話した日", f"{data['days_talked']:,}日", f"最長 {data['longest_streak']:,}日連続"),
                (
                    "いちばん話した日",
                    f"{busiest.month}/{busiest.day}",
                    f"{data['busiest_day']['messages']:,} 吹き出し",
                ),
                ("いちばん話した時間", f"{data['busiest_hour']}時台", ""),
                _initiative(data["conversations"]),
            ]
        ),
        _ranking("よく話したキャラ TOP3", data["ranking"][:3]),
        _timeline("月ごとの吹き出し数", data["months"], "month", months_only=True),
    ]


class StatsDialog(QDialog):
    def __init__(self, window: "OrcaMainWindow") -> None:
        super().__init__(window)
        self.rest = window.rest
        self.setWindowTitle("トーク統計")
        self.resize(860, 700)
        self.setStyleSheet(DIALOG_COMMON_QSS)
        root = QVBoxLayout(self)

        self.tabs = QTabWidget()
        self.period = QComboBox()
        for days, text in PERIODS:
            self.period.addItem(text, days)
        self.talk = QComboBox()
        self.talk.addItem("すべてのトーク", None)
        for c in window.state.get("characters") or []:
            self.talk.addItem(c["name"], int(c["id"]))
        self.year = QComboBox()
        self.overview = self._page("統計", self.period, self.talk)
        self.review = self._page("年間まとめ", self.year)
        root.addWidget(self.tabs, stretch=1)
        self.status = hint_label("")
        root.addWidget(self.status)
        root.addWidget(hint_label(_NOTE))

        self.runner = BusyRunner(self.tabs, self.status)
        self.period.currentIndexChanged.connect(self.load_overview)
        self.talk.currentIndexChanged.connect(self.load_overview)
        self.year.currentIndexChanged.connect(self.load_year)
        self.tabs.currentChanged.connect(lambda i: i == 1 and self.review.count() == 0 and self.load_year())
        self.load_overview()

    def _page(self, title: str, *filters: QWidget) -> QVBoxLayout:
        page = QWidget()
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        for widget in filters:
            row.addWidget(widget)
        row.addStretch(1)
        lay.addLayout(row)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        outer = QVBoxLayout(inner)
        outer.setContentsMargins(0, 0, 6, 0)
        content = QVBoxLayout()
        content.setSpacing(12)
        outer.addLayout(content)
        outer.addStretch(1)
        area.setWidget(inner)
        inner.setObjectName("statPage")
        area.setStyleSheet("QScrollArea, #statPage { background: transparent; }")
        lay.addWidget(area, stretch=1)
        self.tabs.addTab(page, title)
        return content

    def _load(
        self, layout: QVBoxLayout, call: Callable[[], dict[str, Any]], build: Callable[[dict[str, Any]], list[QWidget]]
    ) -> None:
        def show(data: dict[str, Any]) -> None:
            while layout.count():
                layout.takeAt(0).widget().deleteLater()
            for widget in build(data):
                layout.addWidget(widget)

        self.runner.run("集計しています...", call, show)

    def load_overview(self) -> None:
        days: Optional[int] = self.period.currentData()
        start = None if days is None else (date.today() - timedelta(days=days - 1)).isoformat()
        talk = self.talk.currentData()

        def build(data: dict[str, Any]) -> list[QWidget]:
            if not self.year.count():
                self.year.blockSignals(True)
                for year in data["years"]:
                    self.year.addItem(f"{year}年", year)
                self.year.blockSignals(False)
            return overview_widgets(data)

        self._load(self.overview, lambda: self.rest.get_stats(start, talk), build)

    def load_year(self) -> None:
        year = self.year.currentData() or date.today().year
        self._load(self.review, lambda: self.rest.get_year_stats(year), year_widgets)


def open_dialog(window: "OrcaMainWindow") -> None:
    StatsDialog(window).exec()

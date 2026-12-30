"""Desktop statistics dialog against a real hub."""

from __future__ import annotations

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QTableWidget

from pc_app.features.charts import RankedBars, StackedColumns, nice_step
from pc_app.features.stats import StatsDialog
from tests.pc_harness import PCFeatureTestCase


class PCStatsTests(PCFeatureTestCase):
    def test_overview_filters_and_year(self) -> None:
        self.db.add_message(self.cid, "user", "去年の話", created_at="2024-05-05T10:00:00")
        self.db.add_message(self.cid, "user", "おはよう")
        self.db.add_message(self.cid, "assistant", "おはよ！")
        dlg = StatsDialog(self.win)
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        idle = lambda: not dlg.runner.busy
        self.wait(idle)
        self.assertEqual([dlg.year.itemData(i) for i in range(dlg.year.count())][-1], 2024)
        chart = dlg.findChildren(StackedColumns)[0]
        self.assertEqual(sum(chart.points[-1].values), 2)
        chart.grab()  # painting collects the hover areas
        self.assertIn("自分 1 / キャラ 1", chart.tip_at(QPointF(chart.width() / 2, 100)))
        self.assertEqual(dlg.findChildren(RankedBars)[0].bars[0].value, 1)
        self.assertEqual(dlg.findChildren(QTableWidget)[0].rowCount(), 1)

        dlg.period.setCurrentIndex(dlg.period.count() - 1)
        self.wait(idle)
        self.qt.processEvents()
        self.assertGreater(len(dlg.findChildren(StackedColumns)[-1].points), 12)

        dlg.tabs.setCurrentIndex(1)
        self.wait(lambda: idle() and dlg.review.count())
        dlg.year.setCurrentIndex(dlg.year.count() - 1)
        self.wait(idle)
        self.assertEqual(sum(dlg.findChildren(StackedColumns)[-1].points[4].values), 1)
        dlg.grab()

    def test_axis_steps(self) -> None:
        self.assertEqual([nice_step(m, 4) for m in (1, 4, 9, 37, 612, 9000)], [1, 1, 5, 10, 200, 5000])

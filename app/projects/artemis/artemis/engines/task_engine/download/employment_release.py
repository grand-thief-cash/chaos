"""Employment's calendar and short release-window captures share the sink."""
from artemis.engines.task_engine.download.cpi_release import CPIReleaseRefresh, SOURCE_STATE
from artemis.services import employment_release_sources as source


class EmploymentReleaseRefresh(CPIReleaseRefresh):
    label = 'employment'
    metrics = source.EMPLOYMENT_METRICS

    def calendar_rows(self, today):
        return source.collect_calendar(today, state=SOURCE_STATE)

    def day_rows(self, day):
        return source.collect(day, day, state=SOURCE_STATE, include_weekly=False, fast=True)

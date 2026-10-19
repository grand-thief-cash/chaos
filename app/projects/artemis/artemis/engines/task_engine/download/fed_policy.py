"""One minute scheduled capture of the latest official FOMC decision."""
from artemis.engines.task_engine.download.cpi_release import CPIReleaseRefresh, SOURCE_STATE
from artemis.services import fed_policy_sources as source


class FOMCReleaseRefresh(CPIReleaseRefresh):
    label = 'FOMC'
    metrics = frozenset(source.POLICY_METRICS)

    def execute(self, ctx):
        if (ctx.params or {}).get('scope', 'latest') != 'latest':
            raise ValueError('FOMC scope must be latest')
        rows, stats = source.collect(state=SOURCE_STATE)
        ctx.stats.update(stats)
        if not rows and stats['source_errors']:
            raise RuntimeError('Official FOMC source unavailable: ' + str(stats['source_errors']))
        return rows

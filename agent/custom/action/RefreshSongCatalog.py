import logging

from maa.custom_action import CustomAction

from ..utils.CatalogRefresh import CACHED_CATALOG, refresh_catalog
from ..utils.SongCatalog import catalog


logger = logging.getLogger(__name__)


class RefreshSongCatalog(CustomAction):
    def run(self, context, argv):
        try:
            rows = refresh_catalog(CACHED_CATALOG, should_stop=lambda: context.tasker.stopping)
            catalog.cache_clear()
            logger.info("已更新国服曲库，共 %d 首", len(rows))
            return self.RunResult(success=True)
        except (OSError, ValueError, AttributeError, KeyError, TypeError, RuntimeError):
            logger.exception("国服曲库未更新，继续使用现有目录")
            return self.RunResult(success=False)

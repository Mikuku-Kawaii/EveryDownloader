"""动画数据源插件。"""

from app.providers.anime.mikan import MikanProvider
from app.providers.anime.nyaa import NyaaProvider

__all__ = ["MikanProvider", "NyaaProvider"]

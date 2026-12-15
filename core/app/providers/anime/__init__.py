"""动画数据源插件。"""

from app.providers.anime.anilist import AniListProvider
from app.providers.anime.bangumi import BangumiProvider
from app.providers.anime.mikan import MikanProvider
from app.providers.anime.nyaa import NyaaProvider
from app.providers.anime.subsplease import SubsPleaseProvider

__all__ = [
    "AniListProvider",
    "BangumiProvider",
    "MikanProvider",
    "NyaaProvider",
    "SubsPleaseProvider",
]

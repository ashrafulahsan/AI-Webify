"""Data access for galleries."""

from sqlalchemy import select

from app.modules.galleries.models.gallery import Gallery
from app.shared.access.enforcement import unscoped_lookup
from app.shared.repositories.base import BaseRepository


class GalleryRepository(BaseRepository[Gallery]):
    model = Gallery

    async def get_by_slug(self, slug: str) -> Gallery | None:
        return await self.get_by_field("slug", slug)

    @unscoped_lookup
    async def slug_exists(self, slug: str) -> bool:
        """Counts soft-deleted rows, matching the database's unique index."""
        result = await self.session.execute(
            select(select(Gallery.id).where(Gallery.slug == slug).exists())
        )
        return bool(result.scalar_one())

    async def reload(self, gallery: Gallery) -> Gallery:
        """Load `gallery` again, with its items and their files.

        Needed after a flush that deleted an item. `refresh()` cascades its
        expiry to the items (`refresh-expire`, part of `cascade="all"`), and
        after such a flush it does not load their files again: reading one
        while rendering would be lazy IO, `MissingGreenlet` under asyncio. A
        query with `populate_existing` runs the whole eager chain.
        """
        statement = (
            select(Gallery)
            .where(Gallery.id == gallery.id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(statement)).scalar_one()

"""
UCF Crimes: heatmap.py

Heatmap images without a browser. HeatLayer is a py-staticmaps object that draws a heat layer
the way folium's HeatMap did, so the maps keep their look. folium ships its own build of
Leaflet.heat (folium/templates/leaflet_heat.min.js), which differs from upstream Leaflet.heat:
weights aren't scaled by zoom, and intensity is relative to the busiest cell. It:

  1. Projects the points to pixels and merges them into a grid of cells (radius + blur) / 2
     wide; a cell sits at the weighted mean of its points and its intensity is their summed
     weight. Cells whose first point is off the image (by more than radius + blur) are dropped.
  2. Draws each cell as a blurred disc, layered "source over", at opacity
     max(intensity / max(1, busiest cell's intensity), min_opacity).
  3. Colors each pixel from the gradient by its resulting opacity (0-255).

py-staticmaps draws the tiles and does the projection, so the heat lines up with the basemap.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Iterable, Sequence

import numpy as np
import s2sphere  # py-staticmaps' coordinate type
import staticmaps
from PIL import Image, ImageDraw, ImageFilter

# Leaflet.heat's default gradient: (position, RGB). Below the first stop the color is the first
# stop's, as on an HTML canvas gradient.
DEFAULT_GRADIENT = (
    (0.4, (0, 0, 255)),
    (0.6, (0, 255, 255)),
    (0.7, (0, 255, 0)),
    (0.8, (255, 255, 0)),
    (1.0, (255, 0, 0)),
)


@lru_cache(maxsize=None)
def palette(gradient: tuple = DEFAULT_GRADIENT) -> np.ndarray:
    """256 x 3 uint8 colors, indexed by heat opacity."""
    positions = [position for position, _ in gradient]
    colors = np.array([color for _, color in gradient], dtype=float)
    x = np.linspace(0, 1, 256)
    channels = [np.interp(x, positions, colors[:, channel]) for channel in range(3)]
    return np.stack(channels, axis=1).round().astype(np.uint8)


@lru_cache(maxsize=None)
def stamp(radius: int, blur: int) -> np.ndarray:
    """A disc of `radius` softened by `blur`, as opacities 0-1 in a (2r x 2r) array, r = radius + blur.

    Leaflet.heat draws it with a canvas shadow blur of `blur`, which is a Gaussian with
    sigma = blur / 2.
    """
    r = radius + blur
    image = Image.new("L", (2 * r, 2 * r), 0)
    ImageDraw.Draw(image).ellipse((r - radius, r - radius, r + radius, r + radius), fill=255)
    image = image.filter(ImageFilter.GaussianBlur(blur / 2))
    array = np.asarray(image, dtype=np.float32) / 255
    array.setflags(write=False)
    return array


def _js_round(value: float) -> int:
    return math.floor(value + 0.5)


class HeatLayer(staticmaps.Object):
    """A heat layer for a py-staticmaps Context. Pillow rendering only (Context.render_pillow)."""

    def __init__(self, points: Iterable[Sequence[float]], *, radius: int = 25, blur: int = 15,
                 min_opacity: float = 0.5, gradient: tuple = DEFAULT_GRADIENT) -> None:
        """points: (lat, lng, weight) triples. The defaults are folium HeatMap's."""
        super().__init__()
        self._points = [(staticmaps.create_latlng(lat, lng), float(weight))
                        for lat, lng, weight in points if weight > 0]
        self._radius = radius
        self._blur = blur
        self._min_opacity = min_opacity
        self._gradient = gradient

    def extra_pixel_bounds(self) -> tuple[int, int, int, int]:
        r = self._radius + self._blur
        return r, r, r, r

    def bounds(self) -> s2sphere.LatLngRect:
        bounds = s2sphere.LatLngRect()
        for latlng, _ in self._points:
            bounds = bounds.union(s2sphere.LatLngRect.from_point(latlng))
        return bounds

    def cells(self, trans: staticmaps.Transformer) -> tuple[list[tuple[int, int, float]], float]:
        """The points merged into grid cells, as (x, y, intensity) in image pixels, and the
        intensity that maps to full opacity: the busiest cell's, or 1 if that's higher."""
        r = self._radius + self._blur
        cell_size = r / 2
        width, height = trans.image_width(), trans.image_height()
        # key -> [x, y, intensity, (x, y) of the cell's first point]
        grid: dict[tuple[int, int], list] = {}
        busiest = 1.0
        for latlng, weight in self._points:
            x, y = trans.ll2pixel(latlng)
            key = (math.floor(x / cell_size), math.floor(y / cell_size))
            cell = grid.get(key)
            if cell is None:
                cell = grid[key] = [x, y, weight, (x, y)]
            else:
                cell[0] = (cell[0] * cell[2] + x * weight) / (cell[2] + weight)
                cell[1] = (cell[1] * cell[2] + y * weight) / (cell[2] + weight)
                cell[2] += weight
            busiest = max(busiest, cell[2])
        cells = [(_js_round(x), _js_round(y), intensity)
                 for x, y, intensity, (first_x, first_y) in grid.values()
                 if -r <= first_x <= width + r and -r <= first_y <= height + r]
        return cells, busiest

    def opacity(self, trans: staticmaps.Transformer) -> np.ndarray:
        """Heat opacity 0-1 for every image pixel, as an (height x width) array."""
        width, height = trans.image_width(), trans.image_height()
        disc = stamp(self._radius, self._blur)
        r = self._radius + self._blur
        heat = np.zeros((height, width), dtype=np.float32)
        cells, busiest = self.cells(trans)
        for x, y, intensity in cells:
            alpha = max(intensity / busiest, self._min_opacity)
            left, top = x - r, y - r
            sx0, sy0 = max(0, -left), max(0, -top)
            sx1, sy1 = min(2 * r, width - left), min(2 * r, height - top)
            if sx0 >= sx1 or sy0 >= sy1:
                continue
            region = heat[top + sy0:top + sy1, left + sx0:left + sx1]
            region += disc[sy0:sy1, sx0:sx1] * alpha * (1 - region)  # "source over"
        return heat

    def render_pillow(self, renderer: staticmaps.PillowRenderer) -> None:
        # render_objects calls this once per copy of the world that could be in view; the heat
        # is computed for the whole image at once, so draw it on the first (unshifted) pass only.
        if renderer.offset_x() != 0:
            return
        level = np.rint(self.opacity(renderer.transformer()) * 255).astype(np.uint8)
        rgba = np.empty((*level.shape, 4), dtype=np.uint8)
        rgba[..., :3] = palette(self._gradient)[level]
        rgba[..., 3] = level
        renderer.alpha_compose(Image.fromarray(rgba))


def render_heatmap(points: Iterable[Sequence[float]], center: tuple[float, float], zoom: int,
                   size: tuple[int, int], tile_provider: staticmaps.TileProvider,
                   tile_downloader: staticmaps.TileDownloader | None = None, **layer_options) -> Image.Image:
    """A size[0] x size[1] map centered on (lat, lng) `center` at `zoom` with a heat layer of
    (lat, lng, weight) `points`. Blocking (downloads tiles): run it in a thread from async code."""
    context = staticmaps.Context()
    context.set_tile_provider(tile_provider)
    if tile_downloader is not None:
        context.set_tile_downloader(tile_downloader)
    context.set_center(staticmaps.create_latlng(*center))
    context.set_zoom(zoom)
    context.add_object(HeatLayer(points, **layer_options))
    return context.render_pillow(*size)

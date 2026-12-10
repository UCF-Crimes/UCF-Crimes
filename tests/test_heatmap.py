import io

import numpy as np
import pytest
import staticmaps
from PIL import Image

from heatmap import HeatLayer, palette, render_heatmap, stamp

CENTER = (28.55, -81.39)
SIZE = (400, 300)


class BlankTiles(staticmaps.TileDownloader):
    """Serves plain grey tiles instead of downloading them."""

    def __init__(self):
        super().__init__()
        buffer = io.BytesIO()
        Image.new("RGB", (256, 256), (200, 200, 200)).save(buffer, "PNG")
        self.tile = buffer.getvalue()

    def get(self, provider, cache_dir, zoom, x, y):
        return self.tile


PROVIDER = staticmaps.TileProvider("test", url_pattern="http://tiles.invalid/$z/$x/$y.png")


def transformer(zoom=12, size=SIZE, center=CENTER):
    return staticmaps.Transformer(size[0], size[1], zoom, staticmaps.create_latlng(*center), 256)


def offset(trans, dx, dy):
    """(lat, lng) of the pixel (dx, dy) away from the image center."""
    latlng = trans.pixel2ll(trans.image_width() / 2 + dx, trans.image_height() / 2 + dy)
    return latlng.lat().degrees, latlng.lng().degrees


def test_palette_matches_leaflet_heat_gradient():
    colors = palette()
    assert colors.shape == (256, 3)
    assert tuple(colors[0]) == (0, 0, 255)      # below the first stop: blue
    assert tuple(colors[102]) == (0, 0, 255)    # 0.4: blue
    assert tuple(colors[153]) == (0, 255, 255)  # 0.6: cyan
    assert tuple(colors[204]) == (255, 255, 0)  # 0.8: yellow
    assert abs(int(colors[179][0])) <= 5 and colors[179][1] == 255  # 0.7: lime (179 is 0.702)
    assert tuple(colors[255]) == (255, 0, 0)    # 1.0: red


def test_stamp_is_a_soft_disc():
    disc = stamp(25, 15)
    assert disc.shape == (80, 80)
    assert disc[40, 40] == pytest.approx(1.0, abs=0.01)
    assert disc[0, 0] == pytest.approx(0.0, abs=0.01)
    assert 0.2 < disc[40, 40 + 25] < 0.8  # the disc's edge is blurred


def test_single_point_peaks_at_its_pixel_with_min_opacity():
    trans = transformer()
    lat, lng = offset(trans, 30, -20)
    heat = HeatLayer([(lat, lng, 0.3)]).opacity(trans)
    ys, xs = np.indices(heat.shape)
    centroid_x, centroid_y = (xs * heat).sum() / heat.sum(), (ys * heat).sum() / heat.sum()
    x, y = trans.ll2pixel(staticmaps.create_latlng(lat, lng))
    assert abs(centroid_x - x) <= 1 and abs(centroid_y - y) <= 1
    assert heat.max() == pytest.approx(0.5, abs=0.01)  # weight 0.3/64 at zoom 12, clamped to 0.5
    assert heat[0, 0] == 0


def test_points_in_one_cell_merge_and_the_busiest_cell_is_full_opacity():
    trans = transformer()
    one = HeatLayer([(*CENTER, 0.3)]).opacity(trans)
    # Points in the same 20px cell merge into one disc whose intensity is their summed weight,
    # so a stack of calls geocoded to one spot is drawn hot rather than as many layered discs.
    stacked = HeatLayer([(*CENTER, 0.3)] * 2).opacity(trans)
    assert one.max() == pytest.approx(0.5, abs=0.01)  # 0.3, raised to min_opacity
    assert stacked.max() == pytest.approx(0.6, abs=0.01)  # one disc at 0.3 + 0.3, not two layered
    hot = HeatLayer([(*CENTER, 0.3)] * 10).opacity(trans)
    assert hot.max() == pytest.approx(1.0, abs=0.01)
    # Points in different cells whose discs overlap layer up.
    near = HeatLayer([(*CENTER, 0.3), (*offset(trans, 25, 0), 0.3)]).opacity(trans)
    assert near.max() > one.max() + 0.1


def test_intensity_is_relative_to_the_busiest_cell_and_not_scaled_by_zoom():
    for zoom in (11, 14, 18):
        trans = transformer(zoom=zoom)
        assert HeatLayer([(*CENTER, 0.8)]).opacity(trans).max() == pytest.approx(0.8, abs=0.01)
    trans = transformer()
    far_left, far_right = offset(trans, -150, 0), offset(trans, 150, 0)
    heat = HeatLayer([(*far_left, 3.0), (*far_right, 2.4)]).opacity(trans)
    x_left = round(trans.ll2pixel(staticmaps.create_latlng(*far_left))[0])
    x_right = round(trans.ll2pixel(staticmaps.create_latlng(*far_right))[0])
    y = SIZE[1] // 2
    assert heat[y, x_left] == pytest.approx(1.0, abs=0.01)   # busiest cell
    assert heat[y, x_right] == pytest.approx(0.8, abs=0.01)  # 2.4 / 3.0


def test_points_at_or_past_the_edge():
    trans = transformer()
    edge = HeatLayer([(*offset(trans, SIZE[0] / 2 - 2, 0), 0.3)]).opacity(trans)
    assert edge.max() > 0.4 and edge.shape == (SIZE[1], SIZE[0])
    far = HeatLayer([(*offset(trans, SIZE[0] * 3, 0), 0.3)]).opacity(trans)
    assert far.max() == 0
    assert HeatLayer([]).opacity(trans).max() == 0


def test_render_heatmap_draws_heat_over_tiles():
    trans = transformer()
    lat, lng = offset(trans, -60, 40)
    image = render_heatmap([(lat, lng, 0.3)], CENTER, 12, SIZE, PROVIDER, tile_downloader=BlankTiles())
    assert image.size == SIZE
    pixels = np.asarray(image.convert("RGB")).astype(int)
    x, y = (round(v) for v in trans.ll2pixel(staticmaps.create_latlng(lat, lng)))
    assert tuple(pixels[5, 5]) == (200, 200, 200)  # plain tile away from the point
    r, g, b = pixels[y, x]
    assert b > r and b > 200  # half-opacity heat is blue (gradient 0.4-0.6) over the grey tile

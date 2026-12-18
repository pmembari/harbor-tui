"""Camera scale for GeoKit: globe overview, extent fit, and local detail."""
import math

WORLD = 40075016.686
TERRAIN_ZOOM = 5.0
PUBLIC_DEM_MAXZOOM = {"Coarse": 10, "Adaptive": 14, "Detailed": 15}


def camera_for_view(bounds, projected_bounds, viewport, percent, mode="earth",
                    pitch=60, bearing=0, center=None, native_width=1, fit=False):
    """Use a logarithmic map scale, not a percentage of the raster extent.

    1% shows the globe; 100% reaches at least neighbourhood-scale terrain.
    Fit is a separate operation and reports its equivalent slider position.
    """
    left, bottom, right, top = bounds
    ml, mb, mr, mt = projected_bounds
    width, height = viewport
    extent_w = max(1, min(WORLD, abs(mr-ml)))
    extent_h = max(1, min(WORLD, abs(mt-mb)))
    fit_zoom = math.log2(WORLD/512 * min(width/extent_w, height/extent_h)) - .5
    globe_zoom = max(-2., min(2.5, math.log2(min(width,height)*math.pi*.70/512)))
    native_zoom = math.log2(WORLD/512 * max(1, native_width)/extent_w)
    max_zoom = min(19., max(14., fit_zoom, native_zoom if mode == "raster" else 14.))
    percent = max(1., min(100., float(percent)))
    if fit:
        zoom = max(globe_zoom, min(max_zoom, fit_zoom))
        percent = 1 + 99*(zoom-globe_zoom)/(max_zoom-globe_zoom)
    else:
        zoom = globe_zoom + (max_zoom-globe_zoom)*(percent-1)/99
    local = zoom >= TERRAIN_ZOOM
    lon, lat = center if center is not None and not fit else ((left+right)/2,(bottom+top)/2)
    # Keep a nadir camera in orbit; progressively tilt into local relief.
    actual_pitch = min(75., max(0., float(pitch))) * min(1., max(0., (zoom-TERRAIN_ZOOM)/2))
    if fit:
        actual_pitch = min(40., actual_pitch)
    return {
        "center": [(lon+180)%360-180, max(-85.05112878, min(85.05112878, lat))],
        "zoom": zoom, "pitch": actual_pitch, "bearing": bearing,
    }, ("mercator" if local else "globe"), percent


def zoom_offset(percent):
    return (max(1., min(100., float(percent)))-100)/10


def pan_center(center, zoom, viewport, dx, dy, bearing=0):
    """Fallback for panning when a globe edge cannot be unprojected."""
    lon, lat = center
    a = math.radians(bearing)
    x, y = dx*viewport[0], dy*viewport[1]
    scale = 360/(512*2**zoom)
    lon -= (x*math.cos(a)-y*math.sin(a))*scale
    lat += (x*math.sin(a)+y*math.cos(a))*scale*math.cos(math.radians(lat))
    return [(lon+180)%360-180, max(-85.05112878,min(85.05112878,lat))]


def pan_from_frame(center, frame, dx, dy):
    """Apply incremental pointer motion without a round trip to Chromium.

    Use the last rendered camera's local screen-to-ground derivatives (which
    include pitch, bearing and projection). The result is a local approximation
    for drag gestures; exact geographic inspection still uses map.unproject.
    """
    basis = frame.get("pan_basis")
    if basis is None or max(abs(dx),abs(dy)) > .5:
        return pan_center(center, frame["zoom"], frame["viewport"], dx, dy,
                          frame.get("bearing",0))
    lon = center[0] + dx*basis[0][0] + dy*basis[1][0]
    lat = center[1] + dx*basis[0][1] + dy*basis[1][1]
    return [(lon+180)%360-180, max(-85.05112878,min(85.05112878,lat))]


def stac_terrain_camera(points, viewport, percent, pitch, bearing, center, fit=False):
    """Use GeoKit's globe-to-detail scale for STAC's 3D view only.

    The caller retains its existing zoom slider/buttons and 2D zoom behavior.
    A dateline-crossing footprint is fitted to its shorter longitude interval.
    """
    cap = 85.05112878
    points = [(float(x), max(-cap, min(cap, float(y)))) for x, y in points
              if math.isfinite(x) and math.isfinite(y)]
    if points:
        lons, lats = zip(*points)
        full_world = max(lons)-min(lons) >= 359.9 and max(lats)-min(lats) >= 170
        if full_world:
            left, right = -180., 180.
        else:
            anchor = lons[0]
            unwrapped = [anchor + (x-anchor+180)%360-180 for x in lons]
            left, right = min(unwrapped), max(unwrapped)
        bottom, top = min(lats), max(lats)
    else:
        left, bottom, right, top = -180., -cap, 180., cap
    def mercator_y(lat):
        return WORLD/(2*math.pi)*math.asinh(math.tan(math.radians(lat)))
    projected = (left*WORLD/360, mercator_y(bottom), right*WORLD/360, mercator_y(top))
    return camera_for_view((left,bottom,right,top), projected, viewport, percent,
                           "earth", pitch, bearing, center, 1, fit)

"""Estimate the height above a known contact edge in the current mat view."""
import numpy as np
from .geometry import CENTER, distort, rectify


def vertical_axis(mat, cfg):
    # Approximate square-pixel focal length from equal-scale axes of the
    # reference mat homography. Never fit the camera from a partially hidden mat.
    from .geometry import Mat
    ref = Mat(rectify(cfg['corners']), cfg).inv
    axes = ref[:2,:2] - CENTER[:,None]*ref[2,:2]
    denom = ref[2,1]**2 - ref[2,0]**2
    if abs(denom) < 1e-10:
        return None
    f2 = (axes[:,0]@axes[:,0] - axes[:,1]@axes[:,1])/denom
    if not 300**2 < f2 < 2000**2:
        return None
    f = cfg.get('stack_projection_focal_px', np.sqrt(f2))
    k = np.array([[f,0,320],[0,f,240],[0,0,1.]])
    h = mat.inv / mat.inv[2,2]
    basis = np.linalg.solve(k,h[:,:2])
    a,b = basis.T
    if abs(a@b) > .08*np.linalg.norm(a)*np.linalg.norm(b):
        return None
    normal = k @ np.cross(a,b)/np.linalg.norm(a)
    return h, normal


def seam_base(mat, uv, cfg):
    # Invert the plane one cube above the mat, not the table plane.
    axis = vertical_axis(mat, cfg)
    if axis is None:
        return None
    h, normal = axis
    h[:,2] += cfg['cube']*normal
    ray = np.linalg.solve(h, [*rectify(uv), 1.])
    if abs(ray[2]) < 1e-8:
        return None
    x,y = ray[:2]/ray[2]
    return [round(float(x),1),round(float(y)+cfg['center_y']+cfg['cube']/2,1)]


def levels(mat, xy, cfg):
    axis = vertical_axis(mat, cfg)
    if axis is None:
        return None
    h, normal = axis
    base = h @ [xy[0],xy[1]-cfg['center_y']-cfg['cube']/2,1.]
    rays = base + np.arange(5)[:,None]*cfg['cube']*normal
    if np.any(rays[:,2] <= 0):
        return None
    pts = distort(rays[:,:2]/rays[:,2:])
    return pts if np.all(np.diff(pts[:,1]) < -15) else None


def check_height(mat, xy, cfg, seams):
    pts = levels(mat, xy, cfg)
    if pts is None:
        return None
    expected = pts[1:len(seams)+1,1]
    return round(float(np.max(np.abs(expected - seams))),1)

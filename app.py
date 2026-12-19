import inspect

map_kwargs: dict[str, Any] = {
    "lat": float(lat),
    "lon": float(lon),
    "radius_nm": float(radius_nm),
    "heat_points": heat_points,
    "top_spots": zs["ranked"] if show_zones else [],
    "marked_spots": saved_spots,
    "catches": saved_catches,
    "recommended": recs,
    "fit_all": fit_all,
}
sig = inspect.signature(build_map)
accepted = {k: v for k, v in map_kwargs.items() if k in sig.parameters}

try:
    fmap = build_map(**accepted)
except Exception as e:
    st.warning(f"Map render fallback ({type(e).__name__}: {str(e)[:120]}).")
    fmap = build_map(float(lat), float(lon))

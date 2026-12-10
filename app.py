def summarize_species(
    *,
    profile: SpeciesProfile,
    spots: list[dict[str, Any]],
    zone_type: str,
    temp_f: float | None,
    temp_source: str,
    wind_mph: float | None,
    gusts_mph: float | None,
    wind_dir: float | None,
    cloud_pct: float | None,
    precip_in: float | None,
    pressure_hpa: float | None,
    tide_state: str,
    tide_cycle: str,
    moon_phase: str,
    light_window: str,
    clarity_level: str,
    data_completeness: float,
    forecast_window: str,
    context_notes: list[str] | None = None,
    spot_count: int = 20,
) -> dict[str, Any]:
    ranked = sorted(spots, key=lambda x: x["score"], reverse=True)
    top = ranked[0]
    windy = wind_mph is not None and wind_mph >= 14.0
    is_stained = clarity_level == "Stained / Choppy" or windy
    tackle = profile.lure_stained if is_stained else profile.lure_clear

    temp_low, temp_high = profile.preferred_temp_f
    zone_ok = zone_matches(profile, zone_type)
    temp_known = temp_f is not None
    temp_ok = temp_known and temp_low <= temp_f <= temp_high

    habitat_suitability: int | None
    if not temp_known:
        habitat_suitability = None
    else:
        habitat_suitability = 88 if temp_ok else 66
        if not zone_ok:
            habitat_suitability = max(20, habitat_suitability - 25)

    feeding_activity = feeding_score(
        profile,
        tide_state=tide_state,
        tide_cycle=tide_cycle,
        light_window=light_window,
        moon_phase=moon_phase,
        cloud_pct=cloud_pct,
        precip_in=precip_in,
        wind_mph=wind_mph,
    )
    activity_label = feeding_label(feeding_activity)

    confidence = 25
    confidence += {"MEAS": 16, "SST": 12, "USER": 12, "AIR": 4, "NONE": 0}[temp_source]
    confidence += round(15 * data_completeness)
    if tide_state not in ("Slack", "N/A"):
        confidence += 4
    if not zone_ok:
        confidence -= 10
    confidence = max(10, min(60, confidence))

    why: list[str] = []
    if temp_known:
        rng = f"{temp_low:.0f}-{temp_high:.0f}°F"
        src = TEMP_SOURCE_LABEL[temp_source]
        if temp_ok:
            why.append(f"{temp_f:.0f}°F ({src}) is inside the {rng} range for {profile.common_name}.")
        else:
            why.append(
                f"{temp_f:.0f}°F ({src}) is outside the preferred {rng} range, "
                "which lowers suitability."
            )
        if temp_source == "AIR":
            why.append("Air temperature is only a rough proxy for water temperature here.")
    else:
        why.append("No temperature data available: temperature was left out of the score.")
    if not zone_ok:
        why.append(
            f"{profile.common_name} is mainly a {profile.category.lower()} species; "
            f"the selected water type ({zone_type}) is a poor match, so scores are reduced."
        )
    if wind_mph is None or wind_dir is None:
        why.append("Wind data unavailable: wind-based positioning was skipped.")
    elif windy:
        why.append(
            f"Wind {wind_mph:.0f} mph from the {cardinal(wind_dir)} tends to push bait "
            f"toward the downwind ({cardinal(wind_dir + 180.0)}) side, so those zones score higher."
        )
    else:
        why.append(f"Light wind ({wind_mph:.0f} mph) keeps the up-wind side fishable.")
    if tide_state == "N/A":
        pass
    elif tide_state == "Slack":
        why.append("Slack tide: little current movement, so feeding activity is reduced.")
    else:
        pref = "favors" if profile.favor_incoming_tide else "does not specifically favor"
        why.append(
            f"{tide_state} tide gives moving water. {profile.common_name} {pref} an incoming tide."
        )
    if light_window in ("Dawn / Civil Twilight", "Dusk / Civil Twilight", "Night"):
        why.append(f"Low-light window ({light_window}) boosts predator feeding.")
    if is_stained:
        why.append("Stained/choppy water or wind: using the high-visibility lure set.")
    else:
        why.append("Clear water: using the natural, finesse lure set.")

    top_n = max(15, min(25, spot_count))
    return {
        "top": top,
        "ranked": ranked[:top_n],
        "tackle": tackle,
        "is_stained": is_stained,
        "habitat_suitability": habitat_suitability,
        "feeding_activity": feeding_activity,
        "activity_label": activity_label,
        "confidence": confidence,
        "why": why,
        "forage": profile.forage,
        "structures": profile.structures,
        "zone_ok": zone_ok,
        "notes": context_notes or [],
        "forecast_window": forecast_window,
    }

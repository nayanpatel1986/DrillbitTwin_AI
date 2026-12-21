"""Turning recorded samples into chart series, on the server.

A browser cannot draw more points than it has pixels. Rather than sending every sample and letting each device thin
them down - differently on each device, and after paying for the bandwidth - the server reduces the window here, once.

The rule is that a reduced series must not tell a different story from the full one: each bucket contributes the
lowest and the highest sample it holds, with the time each was measured, so a pressure spike or a dropout still
shows. Nothing is averaged away, interpolated or filled in, and stretches with no samples are reported as gaps so
the chart can break the line instead of drawing through them.
"""


def envelope_marks(env, metric):
    """Bucket envelopes -> (time, value) marks in time order: the lowest and the highest sample of each bucket."""
    marks = []
    for (_bucket_epoch, field), value in env.items():
        if field != metric:
            continue
        low = (value["tmin"], value["vmin"])
        high = (value["tmax"], value["vmax"])
        pair = [low, high] if low[0] <= high[0] else [high, low]
        marks.append(pair[0])
        if pair[0] != pair[1]:
            marks.append(pair[1])
    marks.sort(key=lambda item: item[0])
    return marks


def gap_ranges(present_buckets, t0, t1, step):
    """Stretches with no recorded sample, in milliseconds. A gap is reported so the chart can break the line
    there; it is never filled in. A single missing bucket is not a gap (one late sample is not a dropout)."""
    if not step:
        return []
    gaps, run = [], None
    first = int(t0 // step) * step
    for edge in range(int(first), int(t1) + int(step), int(step)):
        if edge in present_buckets:
            if run is not None:
                gaps.append([int(run * 1000), int(edge * 1000)])
                run = None
        elif run is None:
            run = edge
    if run is not None:
        gaps.append([int(run * 1000), int(t1 * 1000)])
    return [g for g in gaps if g[1] - g[0] > 1500 * step]


def envelope_history_rows(env, fields, bucket, discrete=()):
    """Bucket envelopes -> history rows in the shape every existing chart already reads.

    Two rows per bucket: one carrying each field's lowest sample, one carrying its highest. The values are recorded
    samples, so a spike is still in the data; their timestamps are placed inside the bucket they belong to rather
    than at the exact instant of the sample, which at this zoom is well under one pixel. Code fields (slips,
    activity) have no meaningful minimum or maximum, so they carry the bucket's last value in both rows.

    A bucket with no samples produces no rows, so gaps stay gaps.
    """
    discrete = set(discrete or ())
    buckets = {}
    for (bucket_epoch, field), value in env.items():
        buckets.setdefault(bucket_epoch, {})[field] = value
    rows = []
    half = max(bucket / 2.0, 0.001)
    for bucket_epoch in sorted(buckets):
        held = buckets[bucket_epoch]
        low = {"time": bucket_epoch, "_sample_interval_ms": int(bucket * 1000)}
        high = {"time": bucket_epoch + half, "_sample_interval_ms": int(bucket * 1000)}
        for field, value in held.items():
            if fields and field not in fields:
                continue
            if field in discrete:
                low[field] = high[field] = value["vlast"]
            else:
                low[field] = value["vmin"]
                high[field] = value["vmax"]
        rows.append(low)
        if any(k not in ("time", "_sample_interval_ms") for k in high):
            rows.append(high)
    return rows

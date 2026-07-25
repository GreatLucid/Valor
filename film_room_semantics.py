# film_room_semantics.py
"""
VALOR FILM ROOM SEMANTICS
Builds replay-aware turn history summaries from saved lap memory so Film Room can
reason about repeated mistakes, best vs worst examples, current-turn trends, and
session-specific worst turns.
"""
import re


class FilmRoomSemanticsBuilder:
    @staticmethod
    def _safe_float(value, default=None):
        try:
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _turn_key(text):
        raw = str(text or '').strip().lower()
        raw = re.sub(r"[^a-z0-9]+", " ", raw)
        raw = re.sub(r"\s+", " ", raw).strip()
        return raw

    @classmethod
    def resolve_turn_name(cls, query, known_turn_names):
        known = [str(k or '').strip() for k in (known_turn_names or []) if str(k or '').strip()]
        if not known:
            return None
        q = cls._turn_key(query)
        if not q:
            return None
        for k in known:
            if cls._turn_key(k) == q:
                return k
        m = re.search(r"(?:turn|corner|t)?\s*(\d+[a-z]?)", q)
        if m:
            needle = m.group(1)
            for k in known:
                km = re.search(r"(\d+[a-z]?)", cls._turn_key(k))
                if km and km.group(1) == needle:
                    return k
        for k in known:
            kk = cls._turn_key(k)
            if q and (q in kk or kk in q):
                return k
        return None

    @classmethod
    def worst_three_from_map(cls, turn_semantics_map):
        rows = []
        if not isinstance(turn_semantics_map, dict):
            return rows
        for turn_name, sem in turn_semantics_map.items():
            if not isinstance(sem, dict):
                continue
            avg = cls._safe_float(sem.get('avg_loss'), None)
            mx = cls._safe_float(sem.get('max_loss'), sem.get('worst_turn_loss'))
            if avg is None and mx is None:
                continue
            rows.append({
                'turn': str(turn_name),
                'avg_loss': round(float(avg if avg is not None else mx), 3),
                'max_loss': round(float(mx if mx is not None else avg), 3),
                'worst_lap': sem.get('worst_turn_lap'),
                'best_lap': sem.get('best_turn_lap'),
                'root_cause': sem.get('repeated_root_cause') or 'Unknown',
                'visible_stage': sem.get('repeated_visible_stage') or 'Unknown',
                'sample_count': sem.get('sample_count') or 0,
                'trend_label': sem.get('trend_label') or 'stable',
            })
        rows.sort(key=lambda r: (-float(r.get('avg_loss') or 0.0), -float(r.get('max_loss') or 0.0), str(r.get('turn') or '')))
        return rows[:3]

    @staticmethod
    def format_worst_three(rows):
        rows = list(rows or [])[:3]
        if not rows:
            return "I do not have enough saved turn data in Film Room yet."
        bits = []
        for i, row in enumerate(rows, start=1):
            turn = row.get('turn') or row.get('name') or '--'
            avg = row.get('avg_loss') or row.get('loss_seconds')
            root = row.get('root_cause') or row.get('repeated_root_cause')
            try:
                avg_txt = f"{float(avg):.2f}s"
            except Exception:
                avg_txt = "--"
            if root and root not in {'Unknown', '--'}:
                bits.append(f"{i}. {turn}, about {avg_txt}, mostly {root}")
            else:
                bits.append(f"{i}. {turn}, about {avg_txt}")
        return "Your three biggest Film Room turns are " + "; ".join(bits) + "."

    @classmethod
    def build_packet(cls, replay_scoped_laps, focused_turn_name=None, incident_memory=None):
        turn_store = {}
        replay_scoped_laps = list(replay_scoped_laps or [])
        for lap in replay_scoped_laps:
            lap_num = lap.get('lap')
            all_turns = lap.get('all_turns') or {}
            if not isinstance(all_turns, dict):
                continue
            for turn_name, data in all_turns.items():
                if not isinstance(data, dict):
                    continue
                key = str(turn_name or '').strip()
                if not key:
                    continue
                bucket = turn_store.setdefault(key, {
                    'count': 0,
                    'losses': [],
                    'root_counts': {},
                    'visible_counts': {},
                    'best_turn_lap': None,
                    'best_turn_loss': None,
                    'worst_turn_lap': None,
                    'worst_turn_loss': None,
                })
                loss = cls._safe_float(data.get('time_loss_seconds'), None)
                if loss is None:
                    continue
                bucket['count'] += 1
                bucket['losses'].append(loss)
                root = str(data.get('root_cause_stage') or data.get('diagnosis') or 'Unknown').strip() or 'Unknown'
                vis = str(data.get('visible_loss_stage') or 'Unknown').strip() or 'Unknown'
                bucket['root_counts'][root] = bucket['root_counts'].get(root, 0) + 1
                bucket['visible_counts'][vis] = bucket['visible_counts'].get(vis, 0) + 1
                if bucket['best_turn_loss'] is None or loss < bucket['best_turn_loss']:
                    bucket['best_turn_loss'] = round(loss, 3)
                    bucket['best_turn_lap'] = lap_num
                if bucket['worst_turn_loss'] is None or loss > bucket['worst_turn_loss']:
                    bucket['worst_turn_loss'] = round(loss, 3)
                    bucket['worst_turn_lap'] = lap_num

        semantics_map = {}
        repeated_candidates = []
        for turn_name, bucket in turn_store.items():
            losses = bucket['losses']
            if not losses:
                continue
            avg_loss = sum(losses) / len(losses)
            max_loss = max(losses)
            min_loss = min(losses)
            repeated_root = max(bucket['root_counts'].items(), key=lambda kv: kv[1])[0] if bucket['root_counts'] else 'Unknown'
            repeated_root_count = max(bucket['root_counts'].values()) if bucket['root_counts'] else 0
            repeated_visible = max(bucket['visible_counts'].items(), key=lambda kv: kv[1])[0] if bucket['visible_counts'] else 'Unknown'
            repeated_visible_count = max(bucket['visible_counts'].values()) if bucket['visible_counts'] else 0
            trend_label = 'stable'
            if len(losses) >= 4:
                mid = max(1, len(losses) // 2)
                first_avg = sum(losses[:mid]) / max(1, len(losses[:mid]))
                second_avg = sum(losses[mid:]) / max(1, len(losses[mid:]))
                if second_avg < first_avg - 0.03:
                    trend_label = 'improving'
                elif second_avg > first_avg + 0.03:
                    trend_label = 'worsening'
            semantics = {
                'turn': turn_name,
                'sample_count': int(bucket['count']),
                'avg_loss': round(avg_loss, 3),
                'min_loss': round(min_loss, 3),
                'max_loss': round(max_loss, 3),
                'best_turn_lap': bucket['best_turn_lap'],
                'best_turn_loss': bucket['best_turn_loss'],
                'worst_turn_lap': bucket['worst_turn_lap'],
                'worst_turn_loss': bucket['worst_turn_loss'],
                'repeated_root_cause': repeated_root,
                'repeated_root_count': int(repeated_root_count),
                'repeated_visible_stage': repeated_visible,
                'repeated_visible_count': int(repeated_visible_count),
                'trend_label': trend_label,
            }
            semantics_map[turn_name] = semantics
            repeated_candidates.append({
                'turn': turn_name,
                'root_cause': repeated_root,
                'count': int(repeated_root_count),
                'avg_loss': round(avg_loss, 3),
            })

        repeated_candidates.sort(key=lambda x: (-x['count'], -x['avg_loss'], x['turn']))
        focused_key = cls.resolve_turn_name(focused_turn_name, semantics_map.keys()) if focused_turn_name else None
        focused = semantics_map.get(focused_key, {}) if focused_key else {}
        worst_3 = cls.worst_three_from_map(semantics_map)
        moment_index = cls.build_moment_index(replay_scoped_laps, incident_memory=incident_memory, turn_semantics_map=semantics_map)
        return {
            'focused_turn_semantics': focused,
            'focused_turn_name': focused_key or focused_turn_name,
            'turn_semantics_map': semantics_map,
            'repeated_mistakes': repeated_candidates[:5],
            'worst_3_turns': worst_3,
            'worst_3_text': cls.format_worst_three(worst_3),
            'moment_index': moment_index,
            'moment_index_text': cls.format_moment_summary(moment_index),
        }



    # ------------------------------------------------------------------
    # FR04: Race moment index helpers
    # Builds a lightweight session/replay index from existing Valor lap memory.
    # No new telemetry source and no live-state mutation: this simply points
    # Film Room at moments Valor already recorded.
    # ------------------------------------------------------------------
    @classmethod
    def build_moment_index(cls, replay_scoped_laps, incident_memory=None, turn_semantics_map=None):
        laps = [l for l in list(replay_scoped_laps or []) if isinstance(l, dict)]
        laps.sort(key=lambda l: (
            float(l.get('lap_start_session_time') if l.get('lap_start_session_time') is not None else 999999.0),
            int(l.get('lap') or 999999),
        ))
        moments = []

        def _lap_num(rec):
            try:
                return int(rec.get('lap'))
            except Exception:
                return rec.get('lap')

        def _add(kind, label, spoken, *, lap_record=None, lap=None, session_time=None,
                 session_num=None, turn_name=None, loss=None, priority=50, detail=None):
            item = {
                'kind': str(kind or 'moment'),
                'label': str(label or kind or 'Moment'),
                'spoken': str(spoken or label or 'Moment'),
                'priority': int(priority),
            }
            if isinstance(lap_record, dict):
                item['lap'] = _lap_num(lap_record)
                item['session_num'] = lap_record.get('session_num')
                item['session_type'] = lap_record.get('session_type')
                if session_time is None:
                    session_time = lap_record.get('lap_start_session_time')
                item['lap_time_seconds'] = lap_record.get('lap_time_seconds')
            elif lap not in [None, '', '--']:
                item['lap'] = lap
            if session_time not in [None, '', '--']:
                try:
                    item['session_time'] = round(float(session_time), 3)
                except Exception:
                    pass
            if session_num not in [None, '', -1]:
                item['session_num'] = session_num
            if turn_name not in [None, '', '--']:
                item['turn_name'] = str(turn_name)
            if loss not in [None, '', '--']:
                try:
                    item['loss'] = round(float(loss), 3)
                except Exception:
                    item['loss'] = loss
            if detail:
                item['detail'] = str(detail)
            moments.append(item)

        valid_laps = [l for l in laps if cls._safe_float(l.get('lap_time_seconds'), None) is not None]
        clean_laps = [l for l in valid_laps if not l.get('incidents')]
        pace_pool = clean_laps or valid_laps

        if valid_laps:
            first = min(valid_laps, key=lambda l: (
                float(l.get('lap_start_session_time') if l.get('lap_start_session_time') is not None else 999999.0),
                int(l.get('lap') or 999999),
            ))
            final = max(valid_laps, key=lambda l: (
                float(l.get('lap_end_session_time') if l.get('lap_end_session_time') is not None else -1.0),
                int(l.get('lap') or -1),
            ))
            best = min(pace_pool, key=lambda l: float(l.get('lap_time_seconds') or 999999.0))
            worst = max(pace_pool, key=lambda l: float(l.get('lap_time_seconds') or -1.0))
            _add('start', 'Start', f"Start of the run, lap {_lap_num(first)}.", lap_record=first,
                 session_time=first.get('lap_start_session_time'), priority=10)
            _add('finish', 'Finish', f"End of the run, lap {_lap_num(final)}.", lap_record=final,
                 session_time=final.get('lap_end_session_time') or final.get('lap_start_session_time'), priority=15)
            _add('best_lap', 'Best lap', f"Best lap, lap {_lap_num(best)}.", lap_record=best,
                 session_time=best.get('lap_start_session_time'), priority=20)
            _add('worst_lap', 'Worst lap', f"Worst lap, lap {_lap_num(worst)}.", lap_record=worst,
                 session_time=worst.get('lap_start_session_time'), priority=25)

        # Position/racecraft moments from recorded lap positions.
        previous = None
        for rec in valid_laps:
            pos = rec.get('position')
            try:
                pos = int(pos)
            except Exception:
                pos = None
            if previous and pos and previous.get('position'):
                prev_pos = previous.get('position')
                delta = int(prev_pos) - int(pos)
                if delta > 0:
                    _add('overtake', 'Position gained', f"Position gained around lap {_lap_num(rec)}.",
                         lap_record=rec, session_time=rec.get('lap_start_session_time'), priority=35,
                         detail=f"P{prev_pos} to P{pos}")
                elif delta < 0:
                    _add('lost_position', 'Position lost', f"Position lost around lap {_lap_num(rec)}.",
                         lap_record=rec, session_time=rec.get('lap_start_session_time'), priority=36,
                         detail=f"P{prev_pos} to P{pos}")
            if pos:
                previous = {'position': pos, 'record': rec}

        # Traffic/pressure moments from the traffic grade stored in lap memory.
        for rec in valid_laps:
            traffic = str(rec.get('traffic') or '').strip()
            if traffic and traffic.lower() not in {'clear', 'none', '--'}:
                _add('pressure', f"{traffic} moment", f"{traffic} moment on lap {_lap_num(rec)}.",
                     lap_record=rec, session_time=rec.get('lap_start_session_time'), priority=45,
                     detail=traffic)

        # Incidents from lap records and global incident memory.
        seen_inc = set()
        for rec in valid_laps:
            for marker in list(rec.get('incident_markers') or []):
                if not isinstance(marker, dict):
                    continue
                st = marker.get('session_time')
                key = (marker.get('session_num'), marker.get('lap'), st, marker.get('lap_dist_pct'))
                if key in seen_inc:
                    continue
                seen_inc.add(key)
                loc = marker.get('location') or 'incident'
                lap = marker.get('lap') or rec.get('lap')
                _add('incident', 'Incident', f"Incident on lap {lap}, {loc}.", lap=lap,
                     session_time=st, session_num=marker.get('session_num') or rec.get('session_num'),
                     priority=30, detail=f"{marker.get('incidents_added', '')}x {loc}".strip())
        for marker in list(incident_memory or []):
            if not isinstance(marker, dict):
                continue
            st = marker.get('session_time')
            key = (marker.get('session_num'), marker.get('lap'), st, marker.get('lap_dist_pct'))
            if key in seen_inc:
                continue
            seen_inc.add(key)
            loc = marker.get('location') or 'incident'
            lap = marker.get('lap')
            _add('incident', 'Incident', f"Incident on lap {lap}, {loc}.", lap=lap,
                 session_time=st, session_num=marker.get('session_num'), priority=30,
                 detail=f"{marker.get('incidents_added', '')}x {loc}".strip())

        # Biggest turn loss/gain from stored all_turns. This is replay-search glue
        # for "show me where I lost/gained the most".
        worst_turn = None
        best_gain = None
        for rec in valid_laps:
            all_turns = rec.get('all_turns') or {}
            if not isinstance(all_turns, dict):
                continue
            for turn_name, data in all_turns.items():
                if not isinstance(data, dict):
                    continue
                loss = cls._safe_float(data.get('time_loss_seconds'), None)
                if loss is None:
                    continue
                row = (loss, rec, str(turn_name), data)
                if worst_turn is None or loss > worst_turn[0]:
                    worst_turn = row
                if best_gain is None or loss < best_gain[0]:
                    best_gain = row
        if worst_turn:
            loss, rec, turn_name, _data = worst_turn
            _add('biggest_loss', 'Biggest time loss', f"Biggest time loss is {turn_name}, lap {_lap_num(rec)}.",
                 lap_record=rec, session_time=rec.get('lap_start_session_time'), turn_name=turn_name,
                 loss=loss, priority=22, detail=f"{loss:.2f}s lost")
        if best_gain and worst_turn and best_gain[0] < worst_turn[0] - 0.05:
            loss, rec, turn_name, _data = best_gain
            label = 'Biggest gain' if loss < 0 else 'Cleanest weak turn'
            _add('biggest_gain', label, f"Best time swing is {turn_name}, lap {_lap_num(rec)}.",
                 lap_record=rec, session_time=rec.get('lap_start_session_time'), turn_name=turn_name,
                 loss=loss, priority=60, detail=f"{loss:.2f}s")

        # Worst-three semantics as searchable moments too.
        for i, row in enumerate(cls.worst_three_from_map(turn_semantics_map or {}), start=1):
            turn = row.get('turn')
            lap = row.get('worst_lap')
            _add('worst_turn', f"Worst turn {i}", f"Worst-turn item {i}: {turn}.",
                 lap=lap, turn_name=turn, loss=row.get('max_loss') or row.get('avg_loss'),
                 priority=23 + i, detail=row.get('root_cause'))

        # De-dupe by kind/session_time/turn/lap while preserving priority order.
        deduped = []
        seen = set()
        for m in sorted(moments, key=lambda x: (int(x.get('priority') or 99), str(x.get('kind') or ''), str(x.get('label') or ''))):
            key = (m.get('kind'), m.get('session_time'), m.get('lap'), m.get('turn_name'))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(m)
        return deduped[:24]

    @staticmethod
    def format_moment_rows(moments, limit=3):
        rows = []
        for i, m in enumerate(list(moments or [])[:int(limit or 3)], start=1):
            label = str(m.get('label') or m.get('kind') or 'Moment')
            lap = m.get('lap')
            detail = str(m.get('detail') or '').strip()
            turn = str(m.get('turn_name') or '').strip()
            bits = []
            if lap not in [None, '', '--']:
                bits.append(f"L{lap}")
            if turn:
                bits.append(turn)
            if detail:
                bits.append(detail)
            suffix = ' · '.join(bits)
            rows.append(f"{i}) {label}" + (f" · {suffix}" if suffix else ''))
        while len(rows) < int(limit or 3):
            rows.append(f"{len(rows)+1}) --")
        return rows

    @staticmethod
    def format_moment_summary(moments):
        moments = list(moments or [])[:5]
        if not moments:
            return "I do not have enough race moments indexed yet."
        bits = []
        for m in moments:
            label = str(m.get('label') or m.get('kind') or 'moment')
            lap = m.get('lap')
            turn = str(m.get('turn_name') or '').strip()
            piece = label
            if lap not in [None, '', '--']:
                piece += f" on lap {lap}"
            if turn:
                piece += f" at {turn}"
            bits.append(piece)
        return "Key Film Room moments: " + "; ".join(bits) + "."

    # ------------------------------------------------------------------
    # FR02: Deep Film Room turn coaching helpers
    # These helpers deliberately use Valor's existing analyzer field names:
    # baseline_max_brake_pct, driver_max_brake_pct, recommended_gear,
    # driver_gear, baseline_min_speed, driver_min_speed,
    # baseline_brake_release_phase, driver_brake_release_phase,
    # baseline_throttle_phase, driver_throttle_phase,
    # baseline_full_throttle_phase, driver_full_throttle_phase,
    # baseline_steer_peak, driver_steer_peak, steering_state,
    # baseline_exit_speed, driver_exit_speed, root_cause_stage,
    # visible_loss_stage, technique_exact, technique_synthesis.
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_progression_packet(progression_packet):
        if isinstance(progression_packet, dict):
            return dict(progression_packet)
        try:
            import json
            raw = str(progression_packet or '').strip()
            if not raw or raw.startswith('No verified'):
                return {}
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    @classmethod
    def _fmt_pct(cls, value):
        v = cls._safe_float(value, None)
        return '--' if v is None else f"{int(round(v))}%"

    @classmethod
    def _fmt_mph(cls, value):
        v = cls._safe_float(value, None)
        return '--' if v is None else f"{int(round(v))} mph"

    @classmethod
    def _fmt_sec(cls, value):
        v = cls._safe_float(value, None)
        return '--' if v is None else f"{v:.2f}s"

    @classmethod
    def _fmt_gear(cls, value):
        v = cls._safe_float(value, None)
        if v is None or v <= 0:
            return 'gear unknown'
        n = int(round(v))
        suffix = 'th'
        if n % 100 not in (11, 12, 13):
            suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
        return f"{n}{suffix} gear"

    @classmethod
    def _phase_word(cls, phase, *, early=0.36, late=0.66):
        p = cls._safe_float(phase, None)
        if p is None:
            return 'controlled'
        if p <= early:
            return 'fast'
        if p >= late:
            return 'slow'
        return 'medium'

    @classmethod
    def _stage_label(cls, key):
        return {
            'hard_braking': 'hard braking',
            'early_entry': 'early entry',
            'late_entry': 'late entry',
            'early_exit': 'early exit',
            'late_exit': 'late exit',
        }.get(str(key or '').strip().lower(), str(key or '').replace('_', ' ').strip() or 'unknown')

    @classmethod
    def _baseline_trail_style(cls, data):
        peak = cls._safe_float((data or {}).get('baseline_max_brake_pct'), 0.0) or 0.0
        if peak <= 4.0:
            return 'no trail'
        rel = cls._safe_float((data or {}).get('baseline_brake_release_phase'), None)
        if rel is None:
            return 'controlled trail'
        if rel <= 0.38:
            return 'fast trail'
        if rel >= 0.64:
            return 'slow trail'
        return 'medium trail'

    @classmethod
    def _driver_trail_read(cls, data):
        data = data or {}
        state = str(data.get('trail_brake_state') or '').strip().lower()
        release = str(data.get('brake_release_state') or '').strip().lower()
        d_rel = cls._safe_float(data.get('driver_brake_release_phase'), None)
        b_rel = cls._safe_float(data.get('baseline_brake_release_phase'), None)
        if d_rel is not None and b_rel is not None:
            diff = d_rel - b_rel
            if diff <= -0.055:
                return 'trailed too fast'
            if diff >= 0.055:
                return 'trailed too slow'
            return 'trailed right'
        if 'correct' in state or 'good' in release:
            return 'trailed right'
        if 'not enough' in state or 'too early' in state or 'early' in release:
            return 'trailed too fast'
        if 'too long' in state or 'holding' in state or 'late' in release:
            return 'trailed too slow'
        return 'trail was unclear'

    @classmethod
    def _baseline_throttle_style(cls, data):
        data = data or {}
        peak_brake = cls._safe_float(data.get('baseline_max_brake_pct'), 0.0) or 0.0
        pickup = cls._safe_float(data.get('baseline_throttle_phase'), None)
        full = cls._safe_float(data.get('baseline_full_throttle_phase'), None)
        if pickup is None and full is None and peak_brake <= 4.0:
            return 'stay full throttle'
        ref = full if full is not None else pickup
        if ref is None:
            return 'clean throttle out'
        style = cls._phase_word(ref, early=0.62, late=0.84)
        return f"{style} throttle out"

    @classmethod
    def _driver_throttle_read(cls, data):
        data = data or {}
        d = cls._safe_float(data.get('driver_throttle_phase'), None)
        b = cls._safe_float(data.get('baseline_throttle_phase'), None)
        df = cls._safe_float(data.get('driver_full_throttle_phase'), None)
        bf = cls._safe_float(data.get('baseline_full_throttle_phase'), None)
        if d is None or b is None:
            return 'throttle timing unclear'
        diff = d - b
        full_diff = (df - bf) if df is not None and bf is not None else diff
        if diff > 0.05 or full_diff > 0.06:
            return 'throttled out too slow'
        if diff < -0.05 or full_diff < -0.06:
            return 'throttled out too fast'
        return 'throttle timing matched'

    @classmethod
    def _main_fix_text(cls, data):
        data = data or {}
        b_brake = cls._safe_float(data.get('baseline_max_brake_pct'), None)
        d_brake = cls._safe_float(data.get('driver_max_brake_pct'), None)
        if b_brake is not None and d_brake is not None:
            diff = d_brake - b_brake
            if diff >= 10.0:
                return 'take peak brake out and stop over-slowing entry'
            if diff <= -10.0:
                return 'add the missing peak brake before you release'

        trail = cls._driver_trail_read(data)
        if b_brake is not None and b_brake > 4.0:
            if 'too fast' in trail:
                return 'trail the brake longer into the corner'
            if 'too slow' in trail:
                return 'release the brake sooner so the car can rotate'

        throttle = cls._driver_throttle_read(data)
        if throttle == 'throttled out too slow':
            return 'restart throttle sooner once the car is pointed'
        if throttle == 'throttled out too fast':
            return 'wait for rotation before adding throttle'

        b_gear = cls._safe_float(data.get('recommended_gear'), None)
        d_gear = cls._safe_float(data.get('driver_gear'), None)
        if b_gear not in [None, 0] and d_gear not in [None, 0] and int(round(b_gear)) != int(round(d_gear)):
            return f"use {cls._fmt_gear(b_gear)} at the slow point"

        b_min = cls._safe_float(data.get('baseline_min_speed'), None)
        d_min = cls._safe_float(data.get('driver_min_speed'), None)
        if b_min is not None and d_min is not None:
            if d_min < b_min - 1.5:
                return 'carry more minimum speed'
            if d_min > b_min + 2.5:
                return 'slow the car enough before rotation'

        exact = str(data.get('technique_exact') or data.get('technique') or '').strip().rstrip('.')
        if exact:
            return exact[0].lower() + exact[1:] if len(exact) > 1 else exact.lower()
        root = str(data.get('root_cause_stage') or '').strip().lower()
        if root == 'hard_braking':
            return 'clean up the peak brake and stop over-slowing entry'
        if root == 'early_entry':
            return 'set the brake pressure correctly before turn-in'
        if root == 'late_entry':
            return 'fix the trail release through late entry'
        if root == 'early_exit':
            return 'restart throttle sooner once the car is pointed'
        if root == 'late_exit':
            return 'open the hands and commit to throttle sooner'
        return 'match the baseline timing'

    @classmethod
    def _memory_note(cls, turn_name, data=None, semantics=None, progression_packet=None):
        data = data or {}
        semantics = semantics or {}
        progression = cls._parse_progression_packet(progression_packet)
        target = cls._turn_key(turn_name)
        root = str(data.get('root_cause_stage') or semantics.get('repeated_root_cause') or '').strip().lower()
        visible = str(data.get('visible_loss_stage') or semantics.get('repeated_visible_stage') or '').strip().lower()

        # Current replay/session repetition first.
        repeat_count = int(cls._safe_float(semantics.get('repeated_root_count'), 0) or 0)
        samples = int(cls._safe_float(semantics.get('sample_count'), 0) or 0)
        if repeat_count >= 3 and root and root != 'unknown':
            return f"This repeated in this replay: {cls._stage_label(root)} showed up {repeat_count} times."
        if samples >= 3 and repeat_count <= 1 and root and root != 'unknown':
            return 'This looks more like a one-off than your normal pattern in this replay.'

        # Last-five-session memory from DriverProgressionEngine.
        combo_sessions = int(cls._safe_float(progression.get('combo_sessions'), 0) or 0)
        if combo_sessions >= 2:
            for weak in list(progression.get('weak_turns') or []):
                if not isinstance(weak, dict):
                    continue
                cand = cls._turn_key(weak.get('turn'))
                if cand != target:
                    continue
                rc = str(weak.get('root_cause') or '').strip().lower()
                hits = int(cls._safe_float(weak.get('hits', weak.get('samples')), 0) or 0)
                avg = cls._safe_float(weak.get('avg_loss'), None)
                if rc and rc != 'unknown':
                    if avg is not None:
                        return f"This is consistent over your last sessions: {cls._stage_label(rc)}, about {avg:.2f}s average loss."
                    return f"This is consistent over your last sessions: {cls._stage_label(rc)}."
                if hits >= 2:
                    return 'This turn has been part of your recent weak-turn pattern.'
            if root and root != 'unknown':
                return 'This looks more like a one-off than your usual last-session trend.'
        return ''

    @classmethod
    def _steering_grip_note(cls, data):
        data = data or {}
        d = cls._safe_float(data.get('driver_steer_peak'), data.get('steering_deg'))
        b = cls._safe_float(data.get('baseline_steer_peak'), data.get('baseline_steering_deg'))
        state = str(data.get('steering_state') or '').strip().lower()
        if d is not None and b is not None:
            diff = d - b
            # Steering units can be normalized or degrees depending source. Use conservative thresholds.
            if abs(diff) >= 0.08:
                if diff > 0:
                    return 'Steering is higher than reference, which points to front scrub or asking too much rotation from the tire.'
                return 'Steering is lower than reference, so the loss is less about hands and more about speed/brake/throttle timing.'
        if state and state not in {'unknown', '--'}:
            return f"Steering read: {state.replace('_', ' ')}."
        exit_b = cls._safe_float(data.get('baseline_exit_speed'), None)
        exit_d = cls._safe_float(data.get('driver_exit_speed'), None)
        if exit_b is not None and exit_d is not None and exit_d < exit_b - 2.0:
            return 'Exit speed is down, so the mistake is carrying onto the straight.'
        return ''

    @classmethod
    def _asked_personal(cls, text):
        t = str(text or '').lower()
        return any(p in t for p in [
            'what did i', 'what am i', 'why did i', 'why am i', 'how am i', 'how was i',
            'compare', 'wrong', 'fix', 'losing', 'slow', 'my brake', 'my braking', 'my throttle',
            'my gear', 'my speed', 'there', 'here',
        ])

    @classmethod
    def build_deep_turn_answer(cls, text, turn_name, turn_data, *, semantics=None, progression_packet=None, force_compare=False):
        if not turn_name or not isinstance(turn_data, dict) or not turn_data:
            return None
        t = str(text or '').lower()
        personal = force_compare or cls._asked_personal(t)
        b_brake = cls._safe_float(turn_data.get('baseline_max_brake_pct'), None)
        d_brake = cls._safe_float(turn_data.get('driver_max_brake_pct'), None)
        b_gear = cls._safe_float(turn_data.get('recommended_gear'), None)
        d_gear = cls._safe_float(turn_data.get('driver_gear'), None)
        b_min = cls._safe_float(turn_data.get('baseline_min_speed'), None)
        d_min = cls._safe_float(turn_data.get('driver_min_speed'), None)
        b_exit = cls._safe_float(turn_data.get('baseline_exit_speed'), None)
        d_exit = cls._safe_float(turn_data.get('driver_exit_speed'), None)
        loss = cls._safe_float(turn_data.get('time_loss_seconds'), turn_data.get('current_time_loss'))

        if not personal:
            parts = [f"{turn_name} baseline:"]
            if b_brake is not None:
                if b_brake <= 4.0:
                    parts.append('no brake')
                else:
                    parts.append(f"brake {cls._fmt_pct(b_brake)}")
                    parts.append(cls._baseline_trail_style(turn_data))
            else:
                parts.append('brake at the reference')
            if b_gear not in [None, 0]:
                parts.append(f"to {cls._fmt_gear(b_gear)}")
            if b_min is not None:
                parts.append(f"minimum {cls._fmt_mph(b_min)}")
            parts.append(cls._baseline_throttle_style(turn_data))
            steer_note = cls._steering_grip_note(turn_data)
            if steer_note:
                parts.append(steer_note)
            out = ', '.join([p.strip().rstrip('.') for p in parts if p and str(p).strip()]) + '.'
            return re.sub(r'\s+', ' ', out).replace(':,', ':')

        pieces = []
        intro = f"{turn_name}"
        lap = turn_data.get('lap') or turn_data.get('lap_number')
        if lap not in [None, '', '--']:
            intro += f", lap {lap}"
        if loss is not None:
            intro += f" lost {loss:.2f}s"
        pieces.append(intro + ':')

        if d_brake is not None:
            if b_brake is not None:
                diff = d_brake - b_brake
                if abs(diff) >= 1.0:
                    side = 'heavy' if diff > 0 else 'light'
                    pieces.append(f"you braked {cls._fmt_pct(d_brake)}, baseline is {cls._fmt_pct(b_brake)}, {abs(diff):.0f}% {side}")
                else:
                    pieces.append(f"you braked {cls._fmt_pct(d_brake)}, matching baseline")
            else:
                pieces.append(f"you braked {cls._fmt_pct(d_brake)}")
        elif b_brake is not None:
            pieces.append(f"baseline brake is {cls._fmt_pct(b_brake)}")

        if b_brake is not None and b_brake > 4.0:
            trail = cls._driver_trail_read(turn_data)
            base_trail = cls._baseline_trail_style(turn_data)
            if trail == 'trailed right':
                pieces.append(f"trail matched the {base_trail}")
            else:
                pieces.append(f"{trail}; reference is {base_trail}")

        if d_gear not in [None, 0]:
            if b_gear not in [None, 0] and int(round(d_gear)) != int(round(b_gear)):
                pieces.append(f"you used {cls._fmt_gear(d_gear)}, baseline is {cls._fmt_gear(b_gear)}")
            elif b_gear not in [None, 0]:
                pieces.append(f"gear matched at {cls._fmt_gear(d_gear)}")
        elif b_gear not in [None, 0]:
            pieces.append(f"target is {cls._fmt_gear(b_gear)}")

        if d_min is not None:
            if b_min is not None:
                diff = d_min - b_min
                if abs(diff) >= 1.0:
                    side = 'higher' if diff > 0 else 'lower'
                    pieces.append(f"minimum was {cls._fmt_mph(d_min)}, baseline is {cls._fmt_mph(b_min)}, {abs(diff):.0f} mph {side}")
                else:
                    pieces.append(f"minimum speed matched at {cls._fmt_mph(d_min)}")
            else:
                pieces.append(f"minimum was {cls._fmt_mph(d_min)}")

        throttle = cls._driver_throttle_read(turn_data)
        base_thr = cls._baseline_throttle_style(turn_data)
        if throttle == 'throttle timing matched':
            pieces.append(f"throttle matched the {base_thr}")
        elif throttle != 'throttle timing unclear':
            pieces.append(f"{throttle}; reference is {base_thr}")
        elif base_thr:
            pieces.append(f"reference is {base_thr}")

        if b_exit is not None and d_exit is not None and abs(d_exit - b_exit) >= 1.5:
            pieces.append(f"exit speed was {cls._fmt_mph(d_exit)}, baseline is {cls._fmt_mph(b_exit)}")

        steer_note = cls._steering_grip_note(turn_data)
        if steer_note:
            pieces.append(steer_note)

        memory = cls._memory_note(turn_name, data=turn_data, semantics=semantics, progression_packet=progression_packet)
        if memory:
            pieces.append(memory)

        pieces.append(f"Main fix is {cls._main_fix_text(turn_data)}")
        out = ', '.join([p.strip().rstrip('.') for p in pieces if p and str(p).strip()]) + '.'
        out = out.replace(':,', ':')
        return re.sub(r'\s+', ' ', out)

    @classmethod
    def _loss_from_turn_data(cls, data, fallback=None):
        data = data or {}
        for key in ('time_loss_seconds', 'current_time_loss', 'loss_seconds', 'visible_loss_seconds'):
            v = cls._safe_float(data.get(key), None)
            if v is not None:
                return v
        return cls._safe_float(fallback, None)

    @classmethod
    def _pair_value_line(cls, best_data, worst_data, key, label, *, unit='', threshold=0.0, higher_word='higher'):
        bv = cls._safe_float((best_data or {}).get(key), None)
        wv = cls._safe_float((worst_data or {}).get(key), None)
        if bv is None or wv is None:
            return None
        diff = bv - wv
        if abs(diff) < float(threshold or 0.0):
            return None
        if unit == '%':
            return f"{label}: best {int(round(bv))}%, worst {int(round(wv))}%, {abs(diff):.0f}% {'more' if diff > 0 else 'less'} on the good lap"
        if unit == 'mph':
            return f"{label}: best {int(round(bv))} mph, worst {int(round(wv))} mph, {abs(diff):.0f} mph {'better' if diff > 0 else 'lower'} on the good lap"
        if unit == 'deg':
            return f"{label}: best {bv:.1f}, worst {wv:.1f}, {abs(diff):.1f} {'more' if diff > 0 else 'less'} on the good lap"
        return f"{label}: best {bv:.2f}, worst {wv:.2f}"

    @classmethod
    def _phase_pair_line(cls, best_data, worst_data, key, label, *, threshold=0.045):
        bv = cls._safe_float((best_data or {}).get(key), None)
        wv = cls._safe_float((worst_data or {}).get(key), None)
        if bv is None or wv is None or abs(bv - wv) < float(threshold or 0.0):
            return None
        # In Valor turn packets the phase is normalized through the corner.
        # Later brake release usually means a slower/longer trail. Earlier throttle/full-throttle usually means cleaner rotation/drive.
        if 'brake' in label:
            desc = 'slower/longer' if bv > wv else 'faster/shorter'
        else:
            desc = 'later' if bv > wv else 'earlier'
        delta_pct = abs(bv - wv) * 100.0
        return f"{label}: best was {desc} by about {delta_pct:.0f}% of the corner"

    @classmethod
    def build_best_worst_comparison(cls, turn_name, best_data, worst_data, *, best_lap=None, worst_lap=None, semantics=None, progression_packet=None):
        if not turn_name:
            return None
        best_data = dict(best_data or {}) if isinstance(best_data, dict) else {}
        worst_data = dict(worst_data or {}) if isinstance(worst_data, dict) else {}
        semantics = dict(semantics or {}) if isinstance(semantics, dict) else {}

        best_loss = cls._loss_from_turn_data(best_data, semantics.get('best_turn_loss'))
        worst_loss = cls._loss_from_turn_data(worst_data, semantics.get('worst_turn_loss'))
        if best_lap in [None, '', '--']:
            best_lap = best_data.get('lap') or semantics.get('best_turn_lap')
        if worst_lap in [None, '', '--']:
            worst_lap = worst_data.get('lap') or semantics.get('worst_turn_lap')

        has_best_inputs = bool(best_data)
        has_worst_inputs = bool(worst_data)
        if not has_best_inputs and not has_worst_inputs:
            if worst_loss is not None or best_loss is not None:
                bits = [f"{turn_name}: I have the turn ranking, but not full input traces for both examples yet"]
                if worst_lap not in [None, '', '--']:
                    bits.append(f"worst is lap {worst_lap}")
                if best_lap not in [None, '', '--']:
                    bits.append(f"best is lap {best_lap}")
                if worst_loss is not None:
                    bits.append(f"worst loss is {worst_loss:.2f}s")
                if best_loss is not None:
                    bits.append(f"best loss is {best_loss:.2f}s")
                return ', '.join(bits) + '.'
            return None

        intro = f"{turn_name} best versus worst"
        if best_lap not in [None, '', '--'] or worst_lap not in [None, '', '--']:
            intro += f": best lap {best_lap if best_lap not in [None, '', '--'] else '--'}, worst lap {worst_lap if worst_lap not in [None, '', '--'] else '--'}"
        else:
            intro += ':'
        bits = [intro]

        if best_loss is not None and worst_loss is not None:
            delta = worst_loss - best_loss
            if abs(delta) >= 0.01:
                bits.append(f"the difference is about {abs(delta):.2f}s")
        elif worst_loss is not None:
            bits.append(f"worst version lost {worst_loss:.2f}s")
        elif best_loss is not None:
            bits.append(f"best version was {best_loss:.2f}s from reference")

        if not has_best_inputs or not has_worst_inputs:
            missing = 'best' if not has_best_inputs else 'worst'
            bits.append(f"I only have complete input data for the {'worst' if missing == 'best' else 'best'} side, so this comparison is partial")

        for line in [
            cls._pair_value_line(best_data, worst_data, 'driver_max_brake_pct', 'brake', unit='%', threshold=3.0),
            cls._phase_pair_line(best_data, worst_data, 'driver_brake_release_phase', 'trail release', threshold=0.035),
        ]:
            if line:
                bits.append(line)

        bgear = cls._safe_float(best_data.get('driver_gear'), None)
        wgear = cls._safe_float(worst_data.get('driver_gear'), None)
        refgear = cls._safe_float(worst_data.get('recommended_gear'), best_data.get('recommended_gear'))
        if bgear not in [None, 0] and wgear not in [None, 0]:
            if int(round(bgear)) != int(round(wgear)):
                bits.append(f"gear: best used {cls._fmt_gear(bgear)}, worst used {cls._fmt_gear(wgear)}")
            elif refgear not in [None, 0]:
                bits.append(f"gear matched at {cls._fmt_gear(bgear)}")
        elif refgear not in [None, 0]:
            bits.append(f"reference gear is {cls._fmt_gear(refgear)}")

        for line in [
            cls._pair_value_line(best_data, worst_data, 'driver_min_speed', 'minimum speed', unit='mph', threshold=1.0),
            cls._phase_pair_line(best_data, worst_data, 'driver_throttle_phase', 'throttle pickup', threshold=0.035),
            cls._phase_pair_line(best_data, worst_data, 'driver_full_throttle_phase', 'full throttle', threshold=0.045),
            cls._pair_value_line(best_data, worst_data, 'driver_exit_speed', 'exit speed', unit='mph', threshold=1.5),
        ]:
            if line:
                bits.append(line)

        steer_line = None
        bs = cls._safe_float(best_data.get('driver_steer_peak'), None)
        ws = cls._safe_float(worst_data.get('driver_steer_peak'), None)
        if bs is not None and ws is not None:
            diff = bs - ws
            # Handles normalized or degree-ish steering. Conservative threshold.
            threshold = 0.08 if max(abs(bs), abs(ws)) <= 3.0 else 2.0
            if abs(diff) >= threshold:
                steer_line = f"steering: best used {abs(diff):.1f} {'more' if diff > 0 else 'less'} peak steering"
                if diff < 0:
                    steer_line += ', usually a cleaner rotation/grip sign'
        if steer_line:
            bits.append(steer_line)

        root = semantics.get('repeated_root_cause') or worst_data.get('root_cause_stage')
        visible = semantics.get('repeated_visible_stage') or worst_data.get('visible_loss_stage')
        if root and str(root).lower() not in {'unknown', '--'}:
            bits.append(f"pattern is {cls._stage_label(root)}")
        if visible and str(visible).lower() not in {'unknown', '--'}:
            bits.append(f"visible loss shows as {cls._stage_label(visible)}")

        memory = cls._memory_note(turn_name, data=worst_data or best_data, semantics=semantics, progression_packet=progression_packet)
        if memory:
            bits.append(memory)

        fix_source = worst_data or best_data
        if fix_source:
            bits.append(f"Main fix is {cls._main_fix_text(fix_source)}")
        else:
            bits.append("Main fix is to review the worst example against the best example once both traces are captured")
        out = ', '.join([b.strip().rstrip('.') for b in bits if b and str(b).strip()]) + '.'
        out = out.replace(':,', ':')
        return re.sub(r'\s+', ' ', out)
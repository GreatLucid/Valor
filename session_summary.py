"""
VALOR WEEKEND ENGINEER / SESSION SUMMARY BUILDER
Builds a deterministic packet summarizing the current session in coach / engineer language.
"""
import json
import statistics


class WeekendEngineerSummaryBuilder:
    @staticmethod
    def _safe_float(value, default=None):
        try:
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _parse_progression_packet(packet):
        try:
            if isinstance(packet, dict):
                return packet
            return json.loads(str(packet or '{}'))
        except Exception:
            return {}

    @classmethod
    def build_packet(cls, *, track_name, combo_key, session_type, lap_memory, progression_packet=None, current_focus=None, incidents_total=0, event_journal_packet=None):
        laps = [lap for lap in (lap_memory or []) if isinstance(lap, dict)]
        valid_laps = []
        root_counts = {}
        visible_counts = {}
        turn_loss = {}
        turn_hits = {}
        for lap in laps:
            lap_time = cls._safe_float(lap.get('lap_time_seconds'), None)
            if lap_time and lap_time > 0.0:
                valid_laps.append(lap_time)
            all_turns = lap.get('all_turns') or {}
            if isinstance(all_turns, dict):
                items = all_turns.items()
            else:
                items = []
            for turn_name, result in items:
                if not isinstance(result, dict):
                    continue
                loss = cls._safe_float(result.get('time_loss_seconds'), 0.0) or 0.0
                if loss <= 0.02:
                    continue
                root = str(result.get('root_cause_stage') or 'unknown').strip().lower() or 'unknown'
                visible = str(result.get('visible_loss_stage') or 'unknown').strip().lower() or 'unknown'
                root_counts[root] = int(root_counts.get(root, 0)) + 1
                visible_counts[visible] = int(visible_counts.get(visible, 0)) + 1
                tname = str(turn_name or result.get('turn_name') or 'Unknown')
                turn_loss[tname] = float(turn_loss.get(tname, 0.0)) + float(loss)
                turn_hits[tname] = int(turn_hits.get(tname, 0)) + 1
        weak_turns = []
        for turn_name, total_loss in turn_loss.items():
            hits = max(1, int(turn_hits.get(turn_name, 1)))
            weak_turns.append({
                'turn': turn_name,
                'avg_loss': round(total_loss / hits, 3),
                'hits': hits,
            })
        weak_turns.sort(key=lambda x: (-float(x['avg_loss']), -int(x['hits']), x['turn']))
        progression = cls._parse_progression_packet(progression_packet)
        event_packet = cls._parse_progression_packet(event_journal_packet)
        top_root = max(root_counts.items(), key=lambda kv: kv[1])[0] if root_counts else None
        top_visible = max(visible_counts.items(), key=lambda kv: kv[1])[0] if visible_counts else None
        next_focus = str(progression.get('next_focus') or '').strip()
        coaching_emphasis = str(progression.get('coaching_emphasis') or '').strip()
        mastery = progression.get('mastery')
        combo_sessions = progression.get('combo_sessions')
        consistency = progression.get('consistency_score')
        cleanliness = progression.get('cleanliness_score')
        strongest_area = str(progression.get('strongest_area') or '').strip()
        weakest_area = str(progression.get('weakest_area') or '').strip()
        pace_trend = str(progression.get('pace_trend') or '').strip()
        good_note = None
        if valid_laps:
            if len(valid_laps) >= 2:
                recent = valid_laps[-2:]
                if recent[-1] <= min(valid_laps):
                    good_note = 'You finished the run on your best lap.'
                elif recent[-1] <= statistics.median(valid_laps):
                    good_note = 'The run finished in a cleaner window than it started.'
            if not good_note:
                good_note = 'You have banked usable laps to coach from.'
        coaching_priority = None
        if weak_turns:
            coaching_priority = f'Coaching priority is {weak_turns[0]["turn"]} first.'
        elif coaching_emphasis:
            coaching_priority = coaching_emphasis
        elif weakest_area:
            coaching_priority = f'Biggest development area is {weakest_area}.'

        driver_outlook = None
        if pace_trend == 'improving':
            driver_outlook = 'Driver outlook is positive — the combo is trending up.'
        elif pace_trend == 'slipping':
            driver_outlook = 'Driver outlook is under pressure — this combo has been slipping lately.'
        elif strongest_area:
            driver_outlook = f'Driver outlook is stable, with {strongest_area} currently the strongest area.'

        event_story = str(event_packet.get('story_text') or '').strip() if isinstance(event_packet, dict) else ''
        event_counts = event_packet.get('counts') if isinstance(event_packet, dict) else {}
        key_moments = event_packet.get('key_moments') if isinstance(event_packet, dict) else []
        review_moments = event_packet.get('film_room_moments') if isinstance(event_packet, dict) else []

        packet = {
            'track_name': str(track_name or 'the track'),
            'combo_key': str(combo_key or 'unknown'),
            'session_type': str(session_type or 'Unknown'),
            'lap_count': len(laps),
            'valid_lap_count': len(valid_laps),
            'best_lap_seconds': round(min(valid_laps), 3) if valid_laps else None,
            'median_lap_seconds': round(statistics.median(valid_laps), 3) if valid_laps else None,
            'incidents_total': int(incidents_total or 0),
            'top_root_cause': top_root,
            'top_visible_loss': top_visible,
            'weak_turns': weak_turns[:3],
            'current_focus': str(current_focus or '').strip(),
            'next_focus': next_focus,
            'mastery': mastery,
            'combo_sessions': combo_sessions,
            'consistency_score': consistency,
            'cleanliness_score': cleanliness,
            'strongest_area': strongest_area,
            'weakest_area': weakest_area,
            'pace_trend': pace_trend,
            'good_note': good_note,
            'coaching_emphasis': coaching_emphasis,
            'coaching_priority': coaching_priority,
            'driver_outlook': driver_outlook,
            'event_story': event_story,
            'event_counts': event_counts if isinstance(event_counts, dict) else {},
            'key_moments': key_moments[:8] if isinstance(key_moments, list) else [],
            'review_moments': review_moments[:8] if isinstance(review_moments, list) else [],
            'action_plan': [
                (event_story if event_story and event_story != 'No session moments logged yet.' else None),
                (coaching_priority if coaching_priority else None),
                (coaching_emphasis if coaching_emphasis else None),
                (f'Clean up {str(top_root or '').replace("_", " ")} as the recurring root cause.' if top_root else None),
                (f'Biggest current development area is {weakest_area}.' if weakest_area else None),
                (next_focus if next_focus else None),
            ],
        }
        packet['action_plan'] = [x for x in packet['action_plan'] if x][:3]
        return json.dumps(packet, default=str)
"""
VALOR RADIO FLAVOR ENGINE
Deterministic, event-based radio personality for Valor.

This module is intentionally isolated from coaching, telemetry math, PTT routing,
and baseline analysis. It receives already-computed facts and may return one short
radio line. The controller decides whether audio is safe to play.
"""
from __future__ import annotations

from dataclasses import dataclass
import random
import threading
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class FlavorCall:
    text: str
    category: str = "flavor"
    priority: float = 5.0
    dedupe_key: str = ""
    cooldown_sec: float = 45.0
    expires_sec: float = 3.0
    log_color: str = "#66ddff"


class RadioFlavorEngine:
    """Small state machine for earned, race-aware personality calls.

    The engine never speaks directly and never invents facts. Every call is based
    on facts passed in from main.py.
    """

    HUNTED_PASS_LINES = [
        "That's the move. We worked for that one — now breathe and build the gap.",
        'Good pass. You stayed with him, made him defend, and took it clean.',
        "That's him. Nice work. Now don't give it back on exit.",
        'There it is. You kept the pressure on and he finally gave you the door.',
        "Good. That wasn't luck — you set that up for two laps.",
        'Nice move. We were better there, and you made it count.',
        "That's the pass we wanted. Reset your marks and go after the next one.",
        'Good job. You made him uncomfortable and finished it clean.',
        'That was patient. You made the pass happen before you actually made the pass.',
        'Proper move. You did the boring work, then took the fun part.',
        "That's a hunt completed. Now don't stare at the trophy — drive the exit.",
        'Good pressure. He opened the door because you kept knocking.',
        "That's racecraft. Build it, show it, finish it.",
        'Nice. That was not a lunge — that was a plan with wheels.',
    ]

    QUICK_PASS_LINES = [
        'Nice pass. Clean and done.',
        'Good move. Now settle it down and build the gap.',
        "That's clean. Eyes forward.",
        'Good job. No drama, just take the road.',
        'Nice. Keep the rhythm now.',
        "That's one. Reset and go again.",
        'Good move. Quick hands, clean brain.',
        "Nice pass. Don't admire it; make the next corner boring.",
        'Clean move. The kind that keeps the stewards bored.',
        'Good. Took it, settled it, moving on.',
        "That's tidy. Exactly how grown-up race cars should behave.",
        'Nice work. One less problem in front of us.',
    ]

    DEFENSE_UNDER_PRESSURE_LINES = [
        "Good cover. He's still there — keep making him earn it.",
        "Nice defense. Don't relax yet. Hit your exits.",
        'Good job holding him. Now be clean off the corner.',
        "That's strong. Keep the car placed and don't overdrive entry.",
        'Good. You shut that down. Now protect the next braking zone.',
        'Nice work. He had a look, but you kept the door controlled.',
        'Good defending. Stay calm; make him go around the long way.',
        "That's the right idea. Cover once, exit clean, make him reset.",
        "Good placement. You're not blocking; you're making him solve a puzzle.",
        "He's still asking. Keep giving him expensive answers.",
        'Nice. Door managed, exit protected, heart rate optional.',
        "Good hold. Don't drive angry, drive wide enough.",
    ]

    DEFENSE_GAP_OPENED_LINES = [
        'Good work. Gap opened. Now keep him there.',
        "That's better. You broke the pressure — now build clean laps.",
        "Nice hold. He's dropped back; don't give him a reason to come again.",
        "Good defense. Pressure's lighter now. Stay on your marks.",
        'You broke the tow. Breathe once, then get back to work.',
        "That's the gap we needed. Now don't donate it back.",
        'Pressure released. Keep the exits clean and make it boring for him.',
        'Nice job. He had a question, you answered with pace.',
        "That's space. Use it, don't spend it.",
        'Good hold. He can file a complaint with the lap timer.',
    ]

    WIN_LINES = [
        "P1. That's the win. Beautiful drive.",
        'Winner. Controlled it when it mattered.',
        "That's victory. You earned every bit of that.",
        'P1. Great work. We had the pace and you finished the job.',
        'Race win. That was the standard.',
        'P1. Put that one on the wall.',
        "That's the win. Clean enough, fast enough, smart enough.",
        "Winner. The car's coming home first, and so is the story.",
        'P1. Proper job. No footnotes needed.',
        "That's victory. The sim can print the receipt now.",
    ]
    WIN_CLOSE_LINES = [
        "P1. Held it under pressure. That's a proper win.",
        "That's the win. He made you work for it, and you still brought it home.",
        'P1. Last pressure handled. Big-time finish.',
        'Winner. That one had teeth, and you still kept it clean.',
        "That's a close win. Excellent composure when it got loud.",
        'P1. He asked for it late, and you said absolutely not.',
    ]
    PODIUM_LINES = [
        'Podium. P{position}. That was a proper drive.',
        'P{position}. Podium secured. You earned that one.',
        "That's a podium. Good race — calm when it mattered.",
        'P{position}. Strong result. We had to work for that.',
        'Podium finish. Nice job bringing it home.',
        "P{position}. That's silverware behavior.",
        'Podium. Good hands, good decisions, good result.',
        'P{position}. Put that in the good-race folder.',
        "That's a podium. The car can cool down proud.",
        'P{position}. Strong day at the office — if the office had tire smoke.',
    ]
    PODIUM_GAIN_LINES = [
        'P{position}, up {delta}. Podium from there is a serious drive.',
        "Podium, up {delta}. That's exactly how you turn a race around.",
        "P{position}, up {delta}. That wasn't given to us — you drove to it.",
        "Podium from there. That's a proper recovery drive.",
        "P{position}, gained {delta}. That's race management with a trophy attached.",
        'Podium and up {delta}. The grid lied; the race told the truth.',
    ]
    OVERPERFORM_LINES = [
        "P{position}, up {delta}. That's a strong drive.",
        'Good race. You moved forward and kept yourself in it.',
        "Up {delta}. That's what we needed — clean progress.",
        'P{position}. Nice job. You made something out of that one.',
        'That was a proper recovery drive. Up {delta} from the start.',
        'P{position}, up {delta}. That is useful work.',
        "Good forward race. You didn't wait for luck — you made some.",
        'Up {delta}. Quietly excellent, which is still excellent.',
        "P{position}. That's a result built with decisions, not hope.",
        'Good job. You turned the grid into a suggestion.',
        'Up {delta}. The lap chart is going to be nice to look at.',
        'P{position}. That race paid us back.',
    ]
    UNDERPERFORM_LINES = [
        "P{position}, down {lost}. Not the result, but we've got the data.",
        "Tough one. We'll find where it got away from us.",
        "Not our race. Reset — we'll pull it apart and fix it.",
        "P{position}. That one hurt, but there's a lesson in it.",
        "Rough finish. Don't chase it now. We'll review it clean.",
        'P{position}, down {lost}. Leave the emotion in the cockpit; take the data with us.',
        "Tough race. We're not guessing at it — Film Room will tell us where it turned.",
        'Not the result. Good. Now we get useful, not dramatic.',
        "P{position}. That one had a bill attached. We'll find what we paid for.",
        'Rough one. No speeches yet — just breathe and save the lesson.',
        'Down {lost}. It happened. Now we make it worth something.',
        'P{position}. The race took a swing. We answer in review.',
    ]
    NEUTRAL_FINISH_LINES = [
        "P{position}. Solid finish. We'll take the data and sharpen it.",
        'P{position}. Good work bringing it home.',
        'P{position}. Clean enough. Now we find the next step.',
        'P{position}. Bank it. There is pace to pull out of that.',
        'P{position}. Useful race. Not fireworks, but useful.',
        'P{position}. The kind of finish that gives us honest homework.',
        "P{position}. Car home, data home, driver still breathing. We'll take it.",
        'P{position}. Now we turn the run into a better one.',
    ]
    QUAL_LINES = [
        "Qualifying complete. P{position}. Let's get ready to race.",
        "P{position} in quali. We know what we're working with.",
        'Quali done. P{position}. Now we race it forward.',
        'P{position} on the grid. The lap is done; the race is next.',
        'Qualifying over. P{position}. Time to make that grid spot useful.',
        "P{position} in quali. That's the starting point, not the story.",
    ]

    CLEAN_OPENING_LINES = [
        'Clean opening lap. Good. Now settle into the race.',
        "Lap one clean. That's the first job done.",
        'Good start. Survived the mess — now build rhythm.',
        'Nice opening lap. Keep your head in it.',
        "That's a clean start. Now we go to work.",
        'Lap one handled. The race can start acting normal now.',
        'Good. No souvenirs from lap one. Build the pace.',
        "Clean through the opening chaos. That's worth more than it looks.",
        'Nice start. Everybody else can panic; we have marks to hit.',
        'First lap clean. The car is still ours, which is always helpful.',
        'Good opening lap. We kept the nose clean and the plan alive.',
        'Lap one survived. Now stop racing ghosts and drive the next sector.',
    ]
    CLEAN_OPENING_GAIN_LINES = [
        'Clean lap one and up {delta}. Great start. Now settle it down.',
        'Good opening lap. Picked up {delta} and kept it clean.',
        "Up {delta} on lap one and no mess. That's how you start a race.",
        "Clean and up {delta}. Excellent. Now don't spend it all in one corner.",
        'Lap one paid us {delta}. Bank it and drive smart.',
        'Good start. Up {delta}, car clean, brain still online.',
        "Picked up {delta} and stayed clean. That's free money if we protect it.",
        'Up {delta} after the opening lap. Now turn the gain into rhythm.',
    ]

    PB_LINES = [
        "Best lap of the run. That's the pace.",
        'There it is — new best. Keep that reference.',
        "Good lap. That's your best so far.",
        "That's the rhythm. New personal best for the session.",
        'Nice lap. You found time without forcing it.',
        'Best of the run. That one had a little bite to it.',
        "New session best. That's the version of you we like.",
        'Good lap. The stopwatch just became friendlier.',
        "That's your best one. Don't celebrate with extra steering.",
        'Best lap so far. Keep the same calm, not extra bravery.',
        'There it is. Faster, cleaner, and still in one piece.',
        'New best. The data is smiling, professionally.',
    ]
    PB_TARGET_LINES = [
        "Best lap of the run, and the target corner improved. That's exactly the work.",
        'New best. That corner fix is starting to pay.',
        "Best lap, and the target moved forward. That's not accidental.",
        'Good. The lap got quicker because the fix got cleaner.',
        "New best with the target improving. That's the loop working.",
        'That lap proves the corner work. Keep that reference.',
        'Best lap and better through the target. The homework is paying rent.',
        'There it is. You fixed the thing and the stopwatch noticed.',
    ]
    TRUE_PB_LINES = [
        "That's a new Valor PB for this combo. Big lap.",
        "New personal best for the combo. That's real progress.",
        "There it is — fastest we've logged here. Keep that reference.",
        "New Valor PB. That's not a warm-up lap, that's a receipt.",
        "Fastest we've seen from you here. Proper step.",
        'Combo PB. Save that feeling before your brain starts adding nonsense.',
        'New Valor personal best. Big lap, clean proof.',
        "That's your fastest logged lap here. The bar just moved.",
    ]

    FASTEST_LINES = [
        "Fastest in class right now. That's real pace.",
        "That's the quickest lap we've seen in class. Nice work.",
        "Purple in class. Keep it tidy — don't overdrive the next one.",
        "Fastest lap in the room right now. That's a statement.",
        "That's top of the timing sheet. Stay composed.",
        "Fastest right now. Don't let the stopwatch talk you into stupidity.",
        'Top of class. Nice. Now make it repeatable.',
        "That's purple behavior. Calmly continue being annoying to everyone else.",
        'Fastest lap on our timing. The car has officially said hello.',
        "That's pace. Keep it clean and make them come to you.",
    ]
    FASTEST_UNCERTAIN_LINES = [
        'Fastest we can see right now. Good lap.',
        'Top of the timing we have. Keep building.',
        'Best on the data I can see. Nice work.',
        "Timing says you're up there. Keep it tidy.",
        "Fastest from what I've got. Don't argue with it; just repeat it.",
        "That's at the top of our read. Good lap.",
    ]

    TARGET_STREAK_LINES = [
        "That's repeatable now. Good fix at Turn {turn}.",
        "Two better laps through Turn {turn}. That's not luck.",
        'Good. Turn {turn} is starting to come to you.',
        "That's the work paying off. Keep that same reference at Turn {turn}.",
        "Nice. We found something there — don't abandon it.",
        'Turn {turn} is getting obedient. Keep the same hands.',
        "Better again through Turn {turn}. That's a pattern now.",
        'Good work. Turn {turn} is no longer winning the argument.',
        "That's two useful reads at Turn {turn}. Keep trusting that fix.",
        'Turn {turn} is starting to sound less angry. Good.',
    ]

    RECOVERY_LINES = [
        "Good reset after the moment. That's how you stay in the race.",
        'Back under control. Keep building from here.',
        "Good recovery. Don't chase the lost time now.",
        "That's better. Mistake's gone — eyes forward.",
        "Nice reset. We didn't let one moment become three.",
        'Good. You put the fire out before it found friends.',
        "That's the reset we needed. The car believes you again.",
        'Clean lap after the mess. That matters.',
        'Good recovery. No revenge driving, just references.',
        "Back to work. The race doesn't care how dramatic the last lap felt.",
    ]

    WHITE_FLAG_LINES = [
        'White flag. Bring this home.',
        'Final lap. Keep it clean and make him earn it.',
        'One lap. No heroics, no mistakes.',
        'Last lap. Hit your marks and finish the job.',
        'Final lap. This is where calm pays.',
        'White flag. One lap to make this official.',
        'Final lap. Keep the car under you and the story clean.',
        'One more. Do not start inventing new racing lines now.',
        'White flag. Execute the lap you already know how to drive.',
        'Final lap. Simple, clean, done.',
    ]
    WHITE_DEFEND_LINES = [
        "White flag. He's close. Place the car and exit clean.",
        'Final lap, pressure behind. No panic — make him go the long way.',
        "One lap left and he's there. Cover once, exit clean.",
        'White flag. He wants this. Make it expensive.',
        'Final lap defense. Calm hands, ugly doors closed.',
        "Last lap. He's close enough to hope. Do not help him.",
        'White flag. Protect the exits, not your ego.',
        'Final lap. Let him be desperate; you be precise.',
    ]
    WHITE_ATTACK_LINES = [
        "White flag. You're close enough. Set it up, don't force it.",
        'Final lap. One clean chance if he gives it to you.',
        'Last lap. Make him defend before you make the move.',
        'White flag. If the door opens, take it clean.',
        'Final lap attack. Exit first, move second.',
        "One lap. Pressure him into the mistake, don't become the mistake.",
        "White flag. You're in range. Think one corner ahead.",
        'Final lap. Make the move look inevitable.',
    ]

    PRESSURE_BUILDING_LINES = [
        "He's coming into range. Stay clean, especially on exit.",
        "Pressure's building behind. Don't start driving the mirror.",
        "He's close enough now. Hit your marks and make him work.",
        'Car behind is getting interested. Keep the exits strong.',
        "He's there. Calm hands, clean exits.",
        "He's starting to ask questions. Answer with exits.",
        'Pressure behind. The mirror is information, not a steering wheel.',
        "He's closing. Keep the car placed and the lap boring.",
        "He's in the conversation now. Don't let him write it.",
        'Car behind is waking up. Stay tidy and make him overdrive first.',
    ]
    ATTACK_BUILDING_LINES = [
        "You're getting to him. Stay patient — the move's coming.",
        "He's starting to come back to us. Keep the pressure on.",
        "Good. You're close enough to make him think now.",
        "We're better right now. Set it up clean.",
        "He's reachable. Don't force it; make him defend first.",
        "You're arriving. Make him feel you before you show the nose.",
        "He's in range. Build the exit and let the pass come to you.",
        'Good pressure. Keep asking the same question until he answers wrong.',
        "He's starting to look uncomfortable. I enjoy that for us.",
        "We're close. Think setup, not hero move.",
    ]
    INCIDENT_SURVIVED_LINES = [
        "Good avoidance. That's free positions if we keep it clean.",
        'Nice job. You stayed out of the mess.',
        'Good read. Survived the chaos — back to rhythm.',
        "That's discipline. Let everyone else throw it away.",
        'Clean through that. Now reset.',
        'Good eyes. You found the road that still existed.',
        'Nice avoidance. The safest car is usually the fastest one later.',
        "Good. You didn't volunteer for their accident.",
        'Clean through the circus. Back to racing.',
        "Good survival. That was someone else's bad idea.",
    ]

    # Pass F1: cockpit-personality trigger banks. These are intentionally short,
    # deterministic, and context-fed. No trigger below reads telemetry directly.
    PIT_INITIAL_HELLO_LINES = [
        "Welcome to Valor. Give me clean laps, and I’ll turn them into one clear job at a time.",
        "Valor is awake. You drive; I’ll watch the corners, pick the biggest loss, and keep the noise down.",
        "Hello from the pit wall. First clean lap gives me the truth; after that, we start stealing time.",
        "Welcome in. I’m here for the lap time, the traffic, and the occasional emotional support radio call.",
        "Valor online. Bring me one honest lap, and I’ll tell you exactly where the next chunk of time is hiding.",
        "Garage channel is live. We’ll build a reference, pick a target corner, fix it, then go hunting for the next one.",
        "Good, we’re staged. First job: clean read. Second job: make the stopwatch less smug.",
        "Valor’s with you. I’ll stay quiet when quiet helps, and speak when there’s something worth changing.",
        "Welcome to the office. The car does the loud part; I’ll handle the useful part.",
        "I’m your race engineer for this run. No lectures, no data dump — one useful fix at a time.",
        "Valor armed. Give me a lap and I’ll give you a target, not a spreadsheet with attitude.",
        "Hello driver. We’ll keep it simple: clean lap, target corner, fix, repeat. That’s the loop.",
    ]

    PIT_IDLE_READY_LINES = [
        "I'm here. Roll when you're ready.",
        'Ready when you are. Give me one clean read.',
        "Standing by. When you roll, we'll build the reference.",
        "Car's quiet. I'm ready when you are.",
        'Pit lane is calm. Last quiet place on earth before Turn 1.',
        "I'm staged. You drive the car; I'll judge it lovingly.",
        "Radio's awake. The car can stay asleep for one more breath.",
        'Take your time. Fast people also know when not to move yet.',
        "I'm here. No panic, no noise, just us and a very expensive hobby.",
        'Ready when you are. I brought telemetry and emotional support. Mostly telemetry.',
        'Pit lane check: car parked, brain loading, Valor awake.',
        "I'm standing by. The stopwatch is pretending it isn't excited.",
        'No rush. The track will still be rude when we get there.',
        "Car's sitting pretty. When you roll, I'll start being useful again.",
        "I'm quiet for now. That's not a bug; that's restraint.",
        "Ready. Let's leave pit lane with a plan, not a guess.",
        "We're staged. First clean lap buys us the truth.",
        "I'm here. Give me a lap and I'll give you a job.",
        'Pit lane mode: calm, suspiciously peaceful, probably temporary.',
        "Ready when you are. Let's not make the out lap famous.",
        "I'm with you. Roll out when your hands feel honest.",
        "Standing by. The car hasn't lied to me yet today, but give it time.",
        "Six seconds in pit lane and I’m already emotionally invested.",
        "Ready when you are. First clean lap buys us the truth; the rest is negotiation.",
        "I’m here. Roll out calm and let the track reveal the problem child.",
        "Pit lane check complete. Hands calm, brain sharp, ego under supervision.",
        "Ready. We’re not chasing hero laps yet — we’re collecting useful truth.",
        "I’m with you. Leave pit lane like a surgeon, not a YouTube thumbnail.",
    ]
    PIT_IDLE_LONG_LINES = [
        "No rush. When you roll, we'll go back to work.",
        "Still here. I'll stay quiet until there's something worth saying.",
        "Take your time. Once you leave pit lane, I'll pick the run back up.",
        'Still staged. Pit lane is the only place nobody can divebomb us.',
        "I'm still here. I started organizing the brake markers alphabetically.",
        'No pressure. Tiny pressure, because this is racing, but mostly no pressure.',
        "We're parked, we're calm, and the tires are probably judging us.",
        "Still waiting. The track isn't going to improve itself, but it can wait one more breath.",
        'No rush. Better a calm rollout than a dramatic screenshot.',
        "I'm awake. Quiet, but awake. Like a very judgmental pit wall lamp.",
        'Still here. If the car could clear its throat, this would be the moment.',
        'Pit lane continues. I have reviewed the silence and found it acceptable.',
        "Take your time. When you roll, we'll make the data earn its rent.",
        'Still parked. This is technically the safest sector on the circuit.',
        'No rush. The first lap is for truth, not theater.',
        "I'm here. We can sit for a second; confidence is cheaper than repairs.",
        "Still standing by. I promise not to call a target turn while we're literally not moving.",
        "Pit lane's quiet. Enjoy it — the track is about to have opinions.",
        "We're waiting. That's fine. Good runs usually start before the car moves.",
        "Still here. I won't tell anyone you needed a dramatic pause.",
        'No hurry. When you leave, leave like you meant it.',
        "I'm ready. The car is ready. The excuses are under review.",
    ]
    PIT_EXIT_LINES = [
        'Rolling. Build the tires and give me a clean read.',
        'Leaving pit lane. Settle the car before we ask for time.',
        "We're rolling. First job is a clean reference.",
        'Pit exit. Warm the car, not the ego.',
        'Rolling now. Smooth hands until the data gets honest.',
        "Leaving pit lane. Give me one clean lap and I'll find the work.",
        "We're out. Let the tires wake up before you start arguing with them.",
        'Pit lane behind us. Build the run like a professional troublemaker.',
        'Rolling. First lap is a handshake with the combo.',
        "Out of pit lane. No drama yet; we're still introducing ourselves.",
        "We're moving. Bring the car in gently, then we go hunting.",
        "Pit exit complete. Let's turn quiet confidence into lap time.",
    ]
    GRID_PERSONALITY_LINES = [
        'Grid set. Breathe. First job is the launch.',
        'On the grid. Calm hands, eyes up.',
        "Grid ready. Don't race the whole field in the first corner.",
        'Grid set. Win the first decision, not the whole race.',
        'Sitting on the grid. Everybody has a plan; half of them are wrong.',
        'Grid ready. Let the chaos happen around us, not through us.',
        'On the grid. Be sharp, be predictable, be hard to pass.',
        'Ready for green. The first lap is a negotiation, not a crime scene.',
        'Grid set. Breathe once. Then put the car where it belongs.',
        'Locked in. First job: clean launch, second job: still own the car.',
    ]
    FORMATION_PERSONALITY_LINES = [
        'Formation lap. Build heat and keep your eyes up.',
        'Pace lap. Stay loose and watch the accordion.',
        'Formation lap. Calm hands. The race starts before green.',
        'Pace lap. Heat the tires, cool the brain.',
        "Formation lap. Everyone's pretending to be calm. You actually be calm.",
        'Pace lap. Leave room for weirdness — it usually attends.',
        'Formation lap. Build the car, watch the stack, protect the nose.',
        'Pace lap. No trophies here, only mistakes. Avoid those.',
        'Formation lap. Keep the car awake and the hands quiet.',
        'Pace lap. This is where patience starts paying interest.',
    ]
    ONE_TO_GREEN_PERSONALITY_LINES = [
        'One to green. Switch on now.',
        'One to green. Breathe once, then race.',
        'One to green. Eyes up and stay predictable.',
        'One to green. This is the last calm sentence.',
        'One to green. The race is about to get noisy — you stay clean.',
        'One to green. Commit to the launch, not the panic.',
        'One to green. Be the car people trust beside them.',
        'One to green. First lap survival, then we start collecting.',
    ]
    GREEN_PERSONALITY_LINES = [
        'Green. Eyes up.',
        'Green. Clean launch, clean first sector.',
        'Green flag. Go race it clean.',
        'Green. Be decisive, not dramatic.',
        'Green. The nonsense starts now — stay out of it.',
        'Green flag. Launch clean and let the race come to us.',
        'Green. Make the first corner look boring.',
        'Green. Go earn it.',
    ]
    WAITING_FOR_IRACING_LINES = [
        "Valor is armed. Open iRacing and I’ll pick up the session.",
        "I’m staged and waiting for iRacing. The pit wall is open; the track just hasn’t arrived yet.",
        "Waiting for iRacing. I’ve got the radio warm and the judgment calibrated.",
        "Valor is standing by. Launch iRacing and we’ll go from garage silence to useful noise.",
        "No active iRacing session yet. I’m ready when the sim is.",
        "I’m awake. iRacing is the missing ingredient; the sarcasm is already installed.",
        "Valor armed. When iRacing goes live, I’ll read the combo and get to work.",
        "Waiting on the sim. Good news: nobody can lose Turn 1 from here.",
    ]

    APP_UPDATE_AVAILABLE_LINES = [
        "Valor has an update available. Finish the driving first; I’ll keep the admin stuff out of the racing line.",
        "Quick note while we’re calm: a Valor update is available. Race first, buttons later.",
        "Update available for Valor. Nothing dramatic — just pit wall housekeeping after the session.",
        "There’s a Valor update waiting. I’ll mention it here, not halfway through a braking zone like a maniac.",
        "Valor update available. The car gets the track; the app gets attention after the run.",
        "Small garage note: update available. We’ll keep the driving priority where it belongs.",
        "New Valor build is waiting. Not urgent during the run — just don’t let me become vintage software.",
        "Update card is up. Finish the session first; I’m not here to sabotage lap time with admin chores.",
    ]

    BACK_GRID_LINES = [
        "Back of the grid. Perfect — plenty of cars to politely inconvenience.",
        "We’re starting near the back. First job is survival, second job is collection.",
        "Deep grid spot. Good. We don’t need miracles; we need clean decisions and exits.",
        "Starting from the cheap seats. Keep it clean and let the race come backward to us.",
        "Back three. Breathe. Everybody ahead is an opportunity with brake lights.",
        "We’ve got traffic in bulk today. No panic — pass the race one decision at a time.",
        "Deep on the grid. That just means the story has more chapters.",
        "Starting at the back end. Nose clean, exits strong, collect the mistakes they hand us.",
        "We’re not gifted the race from here. Good — earned drives make better stories.",
        "Back row energy. Stay patient, stay surgical, and let them trip over each other first.",
        "A lot of cars ahead. That’s not a problem; that’s inventory.",
        "Deep grid. First lap is not revenge. First lap is staying eligible for lap two.",
    ]

    DAMAGE_DETECTED_LINES = [
        "Repair flag is up. The car is hurt — keep it straight and plan the box.",
        "Damage warning. Don’t argue with the car; nurse it and get it home or box it.",
        "Car took a hit. I can confirm the repair flag, not the exact shop invoice.",
        "Damage likely. Hands calm, wheel straight, no heroics until we know what still works.",
        "Repair flag active. That’s the sim saying the car has opinions. Box if it’s required.",
        "The car is not perfectly happy. Keep it tidy and check whether the steering still feels honest.",
        "Damage call. If it’s pulling, vibrating, or down on pace, don’t make it worse proving a point.",
        "We’ve got a repair signal. Save the car first; lap time can file a complaint later.",
        "Car’s hurt. Don’t add pride damage on top of car damage.",
        "Repair flag. Bring it back smart — mechanics hate surprise confetti.",
    ]

    SIDE_BY_SIDE_SURVIVED_LINES = [
        'Good work. Side by side and clean.',
        'Nice. You gave room and kept the car.',
        "That's controlled. Door closed, race still alive.",
        'Good read. You survived the overlap without panic.',
        'Nice. Two cars entered, and somehow nobody became modern art.',
        "Good room. That's how you fight without throwing the race away.",
        'Clean side by side. Respectful, annoying, effective.',
        'That was tight and tidy. My favorite kind of stressful.',
        "Good control. You left space but didn't leave the race.",
        'Nice work. Door handled, heart rate optional.',
    ]
    INCIDENT_RESET_LINES = [
        "Reset. We're not turning one mistake into three.",
        'Copy. Leave it behind and get back to your marks.',
        'Breathe. Damage is done; now drive the next corner.',
        'Reset the hands. Next job is a clean lap.',
        'Okay. We do not chase the incident; we drive away from it.',
        "Reset. The mistake already spoke. It doesn't get a second sentence.",
        'Copy the moment. Delete the emotion. Next reference.',
        'Breathe. The car needs a driver, not a courtroom.',
        'Reset now. Anger is not a setup change.',
        "It's done. Hands calm, eyes forward, rebuild the lap.",
    ]
    TARGET_FIXED_LINES = [
        "That's fixed. Do not change that reference.",
        'Good. That corner is matched. Keep that exact feel.',
        "There it is. That's the version we keep.",
        "Nice. That target is handled — don't abandon it.",
        'Good fix. The corner finally stopped charging rent.',
        "That's the one. Save that feel and stop negotiating with it.",
        'Target handled. Put a pin in that reference.',
        'Good. That corner just became less expensive.',
        'There it is. Same hands next time.',
        "That's fixed. The stopwatch agrees, and it is rarely polite.",
    ]
    REPEATED_TARGET_MISS_LINES = [
        'Same miss. Reset the reference and be patient with it.',
        "That's the same corner talking back. Slow the hands and fix the phase.",
        "Same issue again. Don't add more effort; clean up the first input.",
        "We're repeating the miss. One calm correction next lap.",
        'Same problem. The corner is not being dramatic — it is being consistent.',
        'We keep paying the same tax there. Change the entry, not the excuses.',
        'Same miss again. Less force, more timing.',
        'That target is still arguing. Win it with patience.',
        'Same phase, same loss. The fix starts before the apex.',
        "We're looping the mistake. Break the loop with one cleaner input.",
    ]
    LONG_BATTLE_ENDED_LINES = [
        'That was a proper fight. Breathe and build the gap.',
        "Good battle. Reset now — don't carry the tension forward.",
        "That fight's over for now. Back to your marks.",
        'Nice work through that battle. Now make the next lap boring.',
        'That was a real scrap. Good. Now stop driving the argument.',
        'Battle cleared. The car can unclench now.',
        'Good fight. Put the elbows away and get back to exits.',
        'That was proper racing. Now make space before he gets new ideas.',
        'Pressure cycle ended. Breathe once, then disappear.',
        'Good job. That battle had plot, but we need lap time now.',
    ]
    POST_RACE_IDLE_LINES = [
        "Take a second. When you're ready, Film Room has the story.",
        'Race is done. Breathe before we judge it.',
        "Parked and complete. We'll pull the story apart clean.",
        "Car's stopped. Let the heart rate come down before the opinions start.",
        'Take a breath. The race is over; the lesson is just starting.',
        "Parked. Good. No cockpit courtroom yet — we'll use data.",
        "Race complete. Sit with it for a second, then we'll go hunting for answers.",
        "Car's quiet. That's usually when the truth gets louder.",
        'Take a second. Replay will be more honest than adrenaline.',
        'Done and parked. Whatever happened, we can make it useful.',
    ]
    FILM_ROOM_AFTER_GOOD_RACE_LINES = [
        "Film Room loaded. Let's find what made that work.",
        "Good. Let's save the parts of that drive we want to repeat.",
        'Film Room is up. Now we turn that result into a reference.',
        "Nice. We don't just celebrate good races — we steal from them.",
        "Film Room open. Let's bottle the fast parts before memory lies.",
        "Good race. Now let's find the corner that deserves a thank-you note.",
        'Replay loaded. This is where a good result becomes a repeatable one.',
        "Film Room ready. Let's see what the stopwatch liked.",
    ]
    FILM_ROOM_AFTER_BAD_RACE_LINES = [
        'Film Room loaded. This is where we turn that race into pace.',
        "Good. Don't judge it from the cockpit — we'll pull it apart clean.",
        "Film Room is up. We'll find where it got away from us.",
        'Replay loaded. The race had opinions; now the data gets a turn.',
        'Good. This is where frustration becomes homework.',
        'Film Room open. No drama, just evidence.',
        "Let's review it clean. Bad races are expensive, so we are getting a receipt.",
        "Replay ready. We'll find the leak and patch the next run.",
    ]
    FILM_ROOM_OPENED_LINES = [
        "Film Room loaded. Let's find the story.",
        "Film Room is up. Show me the moment and we'll go deeper.",
        "Replay loaded. Point me at the problem and I'll bring the flashlight.",
        'Film Room ready. The lap can stop pretending now.',
        "Review mode. Let's make the data talk.",
        'Film Room is live. Time to separate feel from fact.',
        'Replay ready. Show me the corner with attitude.',
        'Film Room loaded. The cockpit had the emotion; this room has the evidence.',
    ]

    QUAL_GREAT_LINES = [
        "P{position} in quali. {pace_note} That's a real launch pad.",
        'Quali complete. P{position}. {pace_note} We can race from there.',
        'P{position} on the grid. {pace_note} Strong session.',
        "P{position} in qualifying. {pace_note} That's a very nice place to start trouble.",
        'Quali done. P{position}. {pace_note} The grid just got interesting.',
        "P{position}. {pace_note} That's not just a lap — that's leverage.",
        'Qualifying complete. P{position}. {pace_note} We have options now.',
        'P{position} on the grid. {pace_note} Good. Make the start worthy of it.',
        "P{position}. {pace_note} That's a proper launch pad, not a suggestion.",
        'Quali result: P{position}. {pace_note} Strong work. Now protect the gift.',
    ]
    QUAL_GOOD_LINES = [
        "P{position} in quali. {pace_note} That's workable.",
        'Quali done. P{position}. {pace_note} We have a race to build.',
        'P{position} on the grid. {pace_note} Good enough to go forward.',
        "Qualifying complete. P{position}. {pace_note} That's a useful starting point.",
        'P{position}. {pace_note} Not bad at all. Now we make it pay.',
        'Quali done. P{position}. {pace_note} The race is very much open.',
        "P{position} on the grid. {pace_note} That's a clean hand to play.",
        "Qualifying result: P{position}. {pace_note} We'll take that and sharpen the first stint.",
        'P{position}. {pace_note} Good enough to be dangerous if we stay clean.',
        'Quali complete. P{position}. {pace_note} Workable, raceable, not boring.',
    ]
    QUAL_MIXED_LINES = [
        'P{position} in quali. {pace_note} Not perfect, but we can race it.',
        "Quali done. P{position}. {pace_note} We'll need the first stint.",
        "P{position} on the grid. {pace_note} There's still work to do.",
        'Qualifying complete. P{position}. {pace_note} The race will have to do some lifting.',
        'P{position}. {pace_note} Not the cleanest story, but still a story.',
        "Quali result: P{position}. {pace_note} We'll need patience and exits.",
        "P{position} on the grid. {pace_note} We didn't steal anything there, but we can race.",
        'Quali done. P{position}. {pace_note} First stint matters now.',
        "P{position}. {pace_note} It's not a parade spot, but it's a fighting spot.",
        'Qualifying over. P{position}. {pace_note} Good. Now we go earn the rest.',
    ]
    QUAL_BAD_LINES = [
        'P{position} in quali. {pace_note} Not the lap, but we race from here.',
        'Quali complete. P{position}. {pace_note} Reset — the race is still open.',
        "P{position} on the grid. {pace_note} We'll have to earn this one.",
        "Qualifying done. P{position}. {pace_note} Not ideal, but the race didn't ask for ideal.",
        "P{position}. {pace_note} That's a recovery job now.",
        'Quali result: P{position}. {pace_note} We start with work to do.',
        "P{position} on the grid. {pace_note} The lap wasn't it. The race can still be.",
        'Quali complete. P{position}. {pace_note} No sulking. We need clean decisions.',
        'P{position}. {pace_note} Tough grid spot. Good — plenty of people to annoy.',
        'Qualifying over. P{position}. {pace_note} We race smarter from here.',
    ]
    QUAL_NO_VALID_LINES = [
        'No valid qualifying lap. Reset. We race from where they put us.',
        "Quali's gone with no clean lap. Breathe — now we race it forward.",
        'No valid lap banked. Not ideal, but the race is still the job.',
        "No clean qualifying time. That's painful, not fatal.",
        'No valid lap. Okay. We start with patience and collect what they give us.',
        'Quali did not give us a lap. The race still owes us chances.',
        'No valid time. Reset the hands, not the whole night.',
        'No clean lap banked. We race from the back of the story, not the end of it.',
        'No valid qualifying lap. Not our proudest paperwork, but we can drive forward.',
        'Qualifying is gone. Good. Now stop looking backward and race the cars in front.',
    ]

    def __init__(self, config=None):
        self.config = config
        self._lock = threading.RLock()
        self._rng = random.Random()
        self.reset_for_new_session(reason="startup")

    def reset_for_new_session(self, reason: str = "") -> None:
        with self._lock:
            self.last_global_call_at = 0.0
            self.calls_this_lap = 0
            self.current_lap = None
            self.last_text_by_category: Dict[str, str] = {}
            self.last_category_at: Dict[str, float] = {}
            self.spoken_keys = set()
            self.session_best_lap = None
            self.last_lap_had_incident = False
            self.last_lap_num = None
            self.last_lap_debug = {}
            self.last_position = None
            self.last_class_position = None
            self.last_seen_lap = None
            self.quick_pass_count = 0
            self.hunted_pass_count = 0
            self.defense_call_count = 0
            self.white_flag_called = False
            self.yellow_watch_active = False
            self.yellow_watch_started_at = 0.0
            self.yellow_watch_incidents = 0
            self.ahead_track = self._empty_track()
            self.behind_track = self._empty_track()
            self.event_state: Dict[str, float] = {}
            self.repeated_target_miss_count = 0
            self.last_target_status_by_turn: Dict[str, str] = {}
            self.last_qual_debug = {}

    def _empty_track(self):
        return {
            "idx": None,
            "started_at": 0.0,
            "last_seen_at": 0.0,
            "close_started_at": 0.0,
            "close_duration": 0.0,
            "min_gap": None,
            "last_gap": None,
            "for_position": False,
            "same_class": False,
        }

    def _cfg(self, name: str, default):
        try:
            return getattr(self.config, name, default)
        except Exception:
            return default

    def enabled(self) -> bool:
        return bool(self._cfg("RADIO_FLAVOR_ENABLED", True)) and str(self._cfg("RADIO_FLAVOR_LEVEL", "subtle")).lower() != "off"

    def _allow(self, flag_name: str) -> bool:
        return self.enabled() and bool(self._cfg(flag_name, True))

    def _min_gap(self) -> float:
        try:
            return float(self._cfg("RADIO_FLAVOR_MIN_GAP_SEC", 45.0))
        except Exception:
            return 45.0

    def _max_per_lap(self) -> int:
        try:
            return max(0, int(self._cfg("RADIO_FLAVOR_MAX_PER_LAP", 1)))
        except Exception:
            return 1

    def _lap_gate(self, lap) -> None:
        if lap is None:
            return
        try:
            lap = int(lap)
        except Exception:
            return
        if self.current_lap != lap:
            self.current_lap = lap
            self.calls_this_lap = 0

    def _choose(self, category: str, lines: Sequence[str]) -> str:
        choices = [str(x) for x in (lines or []) if str(x).strip()]
        if not choices:
            return ""
        last = self.last_text_by_category.get(category)
        if last and len(choices) > 1:
            choices = [x for x in choices if x != last] or choices
        text = self._rng.choice(choices)
        self.last_text_by_category[category] = text
        return text

    def _format_line(self, text: str, context: Optional[Dict] = None) -> str:
        raw = str(text or "").strip()
        if not raw:
            return ""
        ctx = dict(context or {}) if isinstance(context, dict) else {}
        safe = {}
        for k, v in ctx.items():
            try:
                safe[str(k)] = v
            except Exception:
                pass
        try:
            return raw.format(**safe).strip()
        except Exception:
            return raw

    def _can_emit(self, category: str, now: float, *, cooldown: Optional[float] = None, lap=None, dedupe_key: str = "") -> bool:
        if not self.enabled():
            return False
        self._lap_gate(lap)
        if self._max_per_lap() <= 0:
            return False
        if lap is not None and self.calls_this_lap >= self._max_per_lap():
            return False
        if dedupe_key and dedupe_key in self.spoken_keys:
            return False
        global_gap = self._min_gap()
        last_global = float(self.last_global_call_at or 0.0)
        # Finish/flag/system transition calls are deliberate one-off moments.
        # They keep category dedupe/cooldown, but do not get blocked by a random
        # lap flavor that happened moments earlier.
        global_bypass = {
            "finish", "qual_finish", "white_flag", "pit_initial_hello", "pit_idle_ready", "pit_idle_long",
            "pit_exit", "grid_personality", "back_grid_personality", "formation_personality",
            "one_to_green_personality", "green_personality", "post_race_idle",
            "film_room_opened", "film_room_good", "film_room_bad",
            "waiting_for_iracing", "app_update_available", "damage_detected",
        }
        if category not in global_bypass and last_global > 0.0 and (now - last_global) < global_gap:
            return False
        cat_gap = float(cooldown if cooldown is not None else global_gap)
        last_cat = float(self.last_category_at.get(category, 0.0) or 0.0)
        if last_cat > 0.0 and (now - last_cat) < cat_gap:
            return False
        return True

    def _make_call(self, category: str, text: str, *, now: Optional[float] = None, lap=None, dedupe_key: str = "", cooldown: Optional[float] = None, expires: float = 3.0, priority: float = 5.0) -> FlavorCall:
        now = float(now or time.time())
        if not dedupe_key:
            dedupe_key = f"flavor_{category}_{int(now)}"
        self.spoken_keys.add(dedupe_key)
        self.last_category_at[category] = now
        self.last_global_call_at = now
        if lap is not None:
            self._lap_gate(lap)
            self.calls_this_lap += 1
        return FlavorCall(
            text=str(text or "").strip(),
            category=category,
            priority=float(priority),
            dedupe_key=dedupe_key,
            cooldown_sec=float(cooldown if cooldown is not None else self._min_gap()),
            expires_sec=float(expires),
        )

    def release_call(self, call=None, *, dedupe_key: str = "", category: str = "") -> None:
        """Undo the one-shot part of a candidate call if audio did not accept it.

        Flavor calls are intentionally optional, but a busy audio queue should not
        burn the only pit-lane joke or post-race line for the whole stop. This is
        best-effort: it removes the dedupe key and clears category/global timestamps
        only when they still point at this rejected candidate.
        """
        try:
            key = str(dedupe_key or getattr(call, "dedupe_key", "") or "").strip()
            cat = str(category or getattr(call, "category", "") or "").strip()
            if key:
                self.spoken_keys.discard(key)
            if cat and cat in self.last_category_at:
                self.last_category_at.pop(cat, None)
            # Keep global cooldown honest for successfully accepted calls, but if
            # this candidate was rejected immediately, let the next eligible pit
            # or flavor attempt try again instead of waiting the full global gap.
            if cat:
                self.last_global_call_at = 0.0
            try:
                if int(getattr(self, "calls_this_lap", 0) or 0) > 0:
                    self.calls_this_lap = max(0, int(self.calls_this_lap) - 1)
            except Exception:
                pass
        except Exception:
            pass

    @staticmethod
    def _safe_int(value, default=None):
        try:
            if value in [None, "", "--", "Unknown"]:
                return default
            return int(float(value))
        except Exception:
            return default

    @staticmethod
    def _safe_float(value, default=None):
        try:
            if value in [None, "", "--", "Unknown"]:
                return default
            return float(value)
        except Exception:
            return default

    def _update_neighbor_track(self, track: Dict, idx, gap, now: float, *, for_position=False, same_class=False, close_threshold=1.6):
        idx = self._safe_int(idx, None)
        gap = self._safe_float(gap, None)
        if idx is None or idx < 0 or gap is None or gap <= 0.0 or gap > 8.0:
            # Keep a short memory window so a pass can be detected right after the car flips behind.
            if track.get("idx") is not None and now - float(track.get("last_seen_at") or 0.0) > 4.0:
                track.update(self._empty_track())
            return
        if track.get("idx") != idx:
            track.update(self._empty_track())
            track["idx"] = idx
            track["started_at"] = now
            track["close_started_at"] = now if gap <= close_threshold else 0.0
        track["last_seen_at"] = now
        track["last_gap"] = gap
        track["for_position"] = bool(for_position)
        track["same_class"] = bool(same_class)
        prev_min = track.get("min_gap")
        track["min_gap"] = gap if prev_min is None else min(float(prev_min), gap)
        if gap <= close_threshold:
            if not track.get("close_started_at"):
                track["close_started_at"] = now
            track["close_duration"] = max(0.0, now - float(track.get("close_started_at") or now))
        else:
            track["close_started_at"] = 0.0
            track["close_duration"] = 0.0

    def _fmt_position(self, position) -> str:
        pos = self._safe_int(position, 0) or 0
        return str(pos) if pos > 0 else "--"

    def _qual_grid_bucket(self, position: int, field_size: int) -> str:
        if position <= 0:
            return "unknown"
        if position == 1:
            return "pole"
        if position <= 2:
            return "front_row"
        if position <= 3:
            return "top_three"
        if field_size and field_size > 0:
            top_quarter = max(1, int(round(field_size * 0.25)))
            top_half = max(1, int(round(field_size * 0.50)))
            if position <= top_quarter:
                return "top_quarter"
            if position <= top_half:
                return "top_half"
            return "back_half"
        if position <= 6:
            return "top_quarter"
        if position <= 12:
            return "top_half"
        return "back_half"

    def _qual_pace_note(self, best_lap, reference_lap, personal_best=False) -> Tuple[str, str]:
        best = self._safe_float(best_lap, None)
        ref = self._safe_float(reference_lap, None)
        if best is None or best <= 1.0:
            return "no_valid", "No clean time banked."
        if bool(personal_best):
            return "great", "New Valor PB."
        if ref is None or ref <= 1.0:
            return "unknown", "Clean time banked."
        gap = float(best) - float(ref)
        if gap <= -0.010:
            return "great", "New personal pace."
        if gap <= 0.150:
            return "good", "Right on your pace."
        if gap <= 0.450:
            return "mixed", "A little off your best."
        if gap <= 0.850:
            return "bad", "Time left on the table."
        return "bad", "Well off your usual pace."

    def _build_qual_finish_text(self, context: Dict) -> str:
        position = self._safe_int(context.get("position"), 0) or 0
        field_size = self._safe_int(context.get("field_size"), 0) or 0
        best_lap = self._safe_float(context.get("qual_best_lap_seconds"), None)
        reference = self._safe_float(context.get("self_reference_lap_seconds"), None)
        no_valid = bool(context.get("no_valid_lap")) or best_lap is None or best_lap <= 1.0
        if no_valid:
            self.last_qual_debug = {"bucket": "no_valid", "position": position, "best_lap": best_lap, "reference": reference}
            return self._choose("qual_no_valid", self.QUAL_NO_VALID_LINES)

        grid_bucket = self._qual_grid_bucket(position, field_size)
        pace_bucket, pace_note = self._qual_pace_note(best_lap, reference, personal_best=bool(context.get("qual_personal_best")))

        # Two-axis judgment: self pace and actual grid slot. Qualifying can be a
        # good lap with a bad grid, or a rough lap that still leaves you positioned.
        if pace_bucket == "great" or grid_bucket in {"pole", "front_row"}:
            bucket, lines = "great", self.QUAL_GREAT_LINES
        elif pace_bucket == "good" and grid_bucket in {"top_three", "top_quarter", "top_half", "unknown"}:
            bucket, lines = "good", self.QUAL_GOOD_LINES
        elif pace_bucket in {"good", "mixed", "unknown"} or grid_bucket in {"top_three", "top_quarter", "top_half"}:
            bucket, lines = "mixed", self.QUAL_MIXED_LINES
        else:
            bucket, lines = "bad", self.QUAL_BAD_LINES

        self.last_qual_debug = {
            "bucket": bucket,
            "position": position,
            "field_size": field_size,
            "grid_bucket": grid_bucket,
            "pace_bucket": pace_bucket,
            "best_lap": best_lap,
            "reference": reference,
            "personal_best": bool(context.get("qual_personal_best")),
        }
        return self._choose(f"qual_{bucket}", lines).format(position=self._fmt_position(position), pace_note=pace_note)

    def on_event(self, event_name: str, context: Optional[Dict] = None) -> Optional[FlavorCall]:
        """Generic event bridge for non-lap personality moments.

        main.py owns event detection. This method only validates config gates,
        cooldowns, dedupe, and line choice.
        """
        if not self.enabled():
            return None
        context = dict(context or {}) if isinstance(context, dict) else {}
        event = str(event_name or "").strip().lower()
        now = self._safe_float(context.get("now"), time.time()) or time.time()
        lap = self._safe_int(context.get("lap"), None)

        pit_initial_cooldown = float(self._cfg("RADIO_FLAVOR_PIT_INITIAL_COOLDOWN_SEC", 9999.0) or 9999.0)
        pit_ready_cooldown = float(self._cfg("RADIO_FLAVOR_PIT_READY_COOLDOWN_SEC", 45.0) or 45.0)
        pit_long_cooldown = float(self._cfg("RADIO_FLAVOR_PIT_LONG_COOLDOWN_SEC", 90.0) or 90.0)
        pit_exit_cooldown = float(self._cfg("RADIO_FLAVOR_PIT_EXIT_COOLDOWN_SEC", 45.0) or 45.0)
        pit_expires = float(self._cfg("RADIO_FLAVOR_PIT_MIN_EXPIRES_SEC", 12.0) or 12.0)
        wait_cooldown = float(self._cfg("RADIO_FLAVOR_WAITING_FOR_IRACING_COOLDOWN_SEC", 300.0) or 300.0)
        update_cooldown = float(self._cfg("RADIO_FLAVOR_UPDATE_AVAILABLE_COOLDOWN_SEC", 9999.0) or 9999.0)
        damage_cooldown = float(self._cfg("RADIO_FLAVOR_DAMAGE_COOLDOWN_SEC", 75.0) or 75.0)

        event_map = {
            "pit_initial_hello": ("RADIO_FLAVOR_ALLOW_PIT_LANE_CALLS", "pit_initial_hello", self.PIT_INITIAL_HELLO_LINES, pit_initial_cooldown, max(14.0, pit_expires), 3.4),
            "pit_idle_ready": ("RADIO_FLAVOR_ALLOW_PIT_LANE_CALLS", "pit_idle_ready", self.PIT_IDLE_READY_LINES, pit_ready_cooldown, pit_expires, 3.8),
            "pit_idle_long": ("RADIO_FLAVOR_ALLOW_PIT_LANE_CALLS", "pit_idle_long", self.PIT_IDLE_LONG_LINES, pit_long_cooldown, max(12.0, pit_expires), 4.2),
            "pit_exit": ("RADIO_FLAVOR_ALLOW_PIT_LANE_CALLS", "pit_exit", self.PIT_EXIT_LINES, pit_exit_cooldown, 8.0, 3.7),
            "waiting_for_iracing": ("RADIO_FLAVOR_ALLOW_WAITING_FOR_IRACING_CALLS", "waiting_for_iracing", self.WAITING_FOR_IRACING_LINES, wait_cooldown, 20.0, 4.0),
            "app_update_available": ("RADIO_FLAVOR_ALLOW_UPDATE_AVAILABLE_CALLS", "app_update_available", self.APP_UPDATE_AVAILABLE_LINES, update_cooldown, 20.0, 4.2),
            "damage_detected": ("RADIO_FLAVOR_ALLOW_DAMAGE_CALLS", "damage_detected", self.DAMAGE_DETECTED_LINES, damage_cooldown, 12.0, 1.2),
            "grid_ready": ("RADIO_FLAVOR_ALLOW_FORMATION_CALLS", "grid_personality", self.GRID_PERSONALITY_LINES, 9999.0, 4.0, 3.8),
            "back_grid_ready": ("RADIO_FLAVOR_ALLOW_BACK_GRID_CALLS", "back_grid_personality", self.BACK_GRID_LINES, 9999.0, 8.0, 3.1),
            "formation_started": ("RADIO_FLAVOR_ALLOW_FORMATION_CALLS", "formation_personality", self.FORMATION_PERSONALITY_LINES, 9999.0, 4.0, 3.9),
            "one_to_green_personality": ("RADIO_FLAVOR_ALLOW_FORMATION_CALLS", "one_to_green_personality", self.ONE_TO_GREEN_PERSONALITY_LINES, 9999.0, 3.0, 2.6),
            "green_personality": ("RADIO_FLAVOR_ALLOW_GREEN_PERSONALITY_CALLS", "green_personality", self.GREEN_PERSONALITY_LINES, 9999.0, 2.4, 2.2),
            "side_by_side_survived": ("RADIO_FLAVOR_ALLOW_SIDE_BY_SIDE_SURVIVAL_CALLS", "side_by_side_survived", self.SIDE_BY_SIDE_SURVIVED_LINES, 90.0, 3.0, 4.2),
            "incident_reset": ("RADIO_FLAVOR_ALLOW_INCIDENT_RESET_CALLS", "incident_reset", self.INCIDENT_RESET_LINES, 90.0, 3.5, 3.3),
            "long_battle_ended": ("RADIO_FLAVOR_ALLOW_LONG_BATTLE_CALLS", "long_battle_ended", self.LONG_BATTLE_ENDED_LINES, 150.0, 4.0, 4.4),
            "post_race_idle": ("RADIO_FLAVOR_ALLOW_POST_RACE_CALLS", "post_race_idle", self.POST_RACE_IDLE_LINES, 9999.0, 6.0, 4.7),
            "film_room_opened": ("RADIO_FLAVOR_ALLOW_FILM_ROOM_PERSONALITY_CALLS", "film_room_opened", self.FILM_ROOM_OPENED_LINES, 120.0, 5.0, 4.6),
            "film_room_after_good_race": ("RADIO_FLAVOR_ALLOW_FILM_ROOM_PERSONALITY_CALLS", "film_room_good", self.FILM_ROOM_AFTER_GOOD_RACE_LINES, 9999.0, 6.0, 4.4),
            "film_room_after_bad_race": ("RADIO_FLAVOR_ALLOW_FILM_ROOM_PERSONALITY_CALLS", "film_room_bad", self.FILM_ROOM_AFTER_BAD_RACE_LINES, 9999.0, 6.0, 4.4),
        }
        spec = event_map.get(event)
        if not spec:
            return None
        flag, category, lines, cooldown, expires, priority = spec
        if not self._allow(flag):
            return None
        dedupe = str(context.get("dedupe_key") or f"flavor_{event}").strip()
        if event in {"pit_initial_hello"}:
            session_key = str(context.get("session_key") or context.get("session_identity") or context.get("combo_key") or "session").strip() or "session"
            dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{session_key}")
        elif event in {"pit_idle_ready", "pit_idle_long"}:
            stop_started = self._safe_float(context.get("pit_idle_started_at"), None)
            if stop_started is not None:
                dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{int(stop_started)}")
            else:
                dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{lap}_{int(now // 60)}")
        elif event in {"app_update_available"}:
            version = str(context.get("version") or context.get("remote_version") or "update").strip() or "update"
            dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{version}")
        elif event in {"waiting_for_iracing"}:
            dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{int(now // 300)}")
        elif event in {"damage_detected"}:
            dtype = str(context.get("damage_type") or "damage").strip().lower().replace(" ", "_")
            dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{lap}_{dtype}_{int(now // 30)}")
        elif event in {"back_grid_ready"}:
            session_key = str(context.get("session_key") or context.get("session_identity") or "grid").strip() or "grid"
            dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{session_key}")
        elif event in {"side_by_side_survived", "long_battle_ended", "incident_reset", "pit_exit"}:
            dedupe = str(context.get("dedupe_key") or f"flavor_{event}_{lap}_{int(now // 10)}")
        non_lap_events = {
            "pit_initial_hello", "pit_idle_ready", "pit_idle_long", "pit_exit",
            "waiting_for_iracing", "app_update_available", "back_grid_ready", "damage_detected",
            "grid_ready", "formation_started", "one_to_green_personality", "green_personality",
            "post_race_idle", "film_room_opened", "film_room_after_good_race", "film_room_after_bad_race",
        }
        gate_lap = None if event in non_lap_events else lap
        if not self._can_emit(category, now, cooldown=cooldown, lap=gate_lap, dedupe_key=dedupe):
            return None
        text = self._format_line(self._choose(category, lines), context)
        return self._make_call(category, text, now=now, lap=gate_lap, dedupe_key=dedupe, cooldown=cooldown, expires=expires, priority=priority)

    def on_racecraft_update(self, context: Dict) -> List[FlavorCall]:
        if not self.enabled():
            return []
        now = self._safe_float(context.get("now"), time.time()) or time.time()
        lap = self._safe_int(context.get("lap"), None)
        self._lap_gate(lap)
        if bool(context.get("pre_green")):
            # Cars joining the grid, gridding late, or rolling in formation are
            # not real pass/defense outcomes. Reset battle-tracking memory so
            # pre-green field churn cannot become a fake "good job losing him"
            # or pass-praise call when the race starts.
            self.ahead_track = self._empty_track()
            self.behind_track = self._empty_track()
            self.last_position = None
            self.last_class_position = None
            return []
        if bool(context.get("on_pit_road")) or bool(context.get("incident_active")):
            return []
        flags = self._safe_int(context.get("flags"), 0) or 0
        if bool(context.get("yellow_active")) or flags & 0x0008:
            return []

        pos = self._safe_int(context.get("position"), None)
        cpos = self._safe_int(context.get("class_position"), None)
        ahead_idx = self._safe_int(context.get("ahead_idx"), None)
        behind_idx = self._safe_int(context.get("behind_idx"), None)
        ahead_gap = self._safe_float(context.get("ahead_gap"), None)
        behind_gap = self._safe_float(context.get("behind_gap"), None)
        ahead_for_position = bool(context.get("ahead_for_position"))
        behind_for_position = bool(context.get("behind_for_position"))
        ahead_same_class = bool(context.get("ahead_same_class", ahead_for_position))
        behind_same_class = bool(context.get("behind_same_class", behind_for_position))

        prev_pos = self.last_position
        prev_cpos = self.last_class_position
        prev_ahead = dict(self.ahead_track)
        prev_behind = dict(self.behind_track)

        self._update_neighbor_track(self.ahead_track, ahead_idx, ahead_gap, now, for_position=ahead_for_position, same_class=ahead_same_class)
        self._update_neighbor_track(self.behind_track, behind_idx, behind_gap, now, for_position=behind_for_position, same_class=behind_same_class)

        calls: List[FlavorCall] = []

        pos_gain = 0
        if prev_pos is not None and pos is not None and pos > 0 and prev_pos > 0:
            pos_gain = max(0, int(prev_pos) - int(pos))
        class_gain = 0
        if prev_cpos is not None and cpos is not None and cpos > 0 and prev_cpos > 0:
            class_gain = max(0, int(prev_cpos) - int(cpos))
        gained = max(pos_gain, class_gain)

        # Pass praise is intentionally not every overtake. It requires a real chase,
        # a close pass, or a multi-position scoring gain, plus long cooldowns.
        if gained > 0 and self._allow("RADIO_FLAVOR_ALLOW_PASS_CALLS"):
            close_duration = float(prev_ahead.get("close_duration") or 0.0)
            min_gap = self._safe_float(prev_ahead.get("min_gap"), 99.0) or 99.0
            was_position_fight = bool(prev_ahead.get("for_position") or prev_ahead.get("same_class"))
            tracked_recently = bool(prev_ahead.get("idx") is not None and (now - float(prev_ahead.get("last_seen_at") or 0.0)) <= 5.0)
            if tracked_recently and was_position_fight and close_duration >= 24.0 and min_gap <= 1.6:
                category = "hunted_pass"
                if self._can_emit(category, now, cooldown=75.0, lap=lap, dedupe_key=f"flavor_hunted_{prev_ahead.get('idx')}_{lap}"):
                    text = self._choose(category, self.HUNTED_PASS_LINES)
                    calls.append(self._make_call(category, text, now=now, lap=lap, dedupe_key=f"flavor_hunted_{prev_ahead.get('idx')}_{lap}", cooldown=75.0, expires=4.0))
                    self.hunted_pass_count += 1
            elif (tracked_recently and was_position_fight and (close_duration >= 8.0 or min_gap <= 0.75)) or gained >= 2:
                category = "quick_pass"
                if self.quick_pass_count < 2 and self._can_emit(category, now, cooldown=105.0, lap=lap, dedupe_key=f"flavor_quick_pass_{lap}_{pos}"):
                    text = self._choose(category, self.QUICK_PASS_LINES)
                    calls.append(self._make_call(category, text, now=now, lap=lap, dedupe_key=f"flavor_quick_pass_{lap}_{pos}", cooldown=105.0, expires=3.0))
                    self.quick_pass_count += 1

        # Defense praise while still under pressure. It must not imply the fight is over.
        if not calls and self._allow("RADIO_FLAVOR_ALLOW_DEFENSE_CALLS"):
            if behind_for_position and behind_gap is not None and 0.0 < behind_gap <= 1.15:
                close_duration = float(self.behind_track.get("close_duration") or 0.0)
                if close_duration >= 12.0 and self._can_emit("defense_pressure", now, cooldown=60.0, lap=lap, dedupe_key=f"flavor_defense_pressure_{lap}"):
                    text = self._choose("defense_pressure", self.DEFENSE_UNDER_PRESSURE_LINES)
                    calls.append(self._make_call("defense_pressure", text, now=now, lap=lap, dedupe_key=f"flavor_defense_pressure_{lap}", cooldown=60.0, expires=2.5))
                    self.defense_call_count += 1
            elif prev_behind.get("idx") is not None and bool(prev_behind.get("for_position") or prev_behind.get("same_class")):
                close_duration = float(prev_behind.get("close_duration") or 0.0)
                was_close = close_duration >= 20.0 or (self._safe_float(prev_behind.get("min_gap"), 99.0) or 99.0) <= 0.9
                gap_open = bool(behind_gap is None or behind_gap >= 1.8 or behind_idx != prev_behind.get("idx"))
                if was_close and gap_open and self._can_emit("defense_gap_opened", now, cooldown=90.0, lap=lap, dedupe_key=f"flavor_defense_opened_{lap}"):
                    text = self._choose("defense_gap_opened", self.DEFENSE_GAP_OPENED_LINES)
                    calls.append(self._make_call("defense_gap_opened", text, now=now, lap=lap, dedupe_key=f"flavor_defense_opened_{lap}", cooldown=90.0, expires=3.0))

        # Long battles are emotional, but only fire after real sustained pressure
        # ends. This uses the same neighbor tracks as pass/defense and does not
        # touch tactical racecraft calls.
        if not calls and self._allow("RADIO_FLAVOR_ALLOW_LONG_BATTLE_CALLS"):
            min_sec = self._safe_float(self._cfg("RADIO_FLAVOR_LONG_BATTLE_MIN_SEC", 45.0), 45.0) or 45.0
            close_gap = self._safe_float(self._cfg("RADIO_FLAVOR_LONG_BATTLE_CLOSE_GAP_SEC", 1.6), 1.6) or 1.6
            battle_candidates = []
            for side, prev_track, current_idx, current_gap in (
                ("ahead", prev_ahead, ahead_idx, ahead_gap),
                ("behind", prev_behind, behind_idx, behind_gap),
            ):
                if prev_track.get("idx") is None:
                    continue
                was_fight = bool(prev_track.get("for_position") or prev_track.get("same_class"))
                close_duration = float(prev_track.get("close_duration") or 0.0)
                min_gap = self._safe_float(prev_track.get("min_gap"), 99.0) or 99.0
                gap_open = bool(current_gap is None or current_gap >= 2.2 or current_idx != prev_track.get("idx"))
                if was_fight and gap_open and close_duration >= min_sec and min_gap <= close_gap:
                    battle_candidates.append((side, close_duration, prev_track.get("idx")))
            if battle_candidates:
                side, close_duration, old_idx = max(battle_candidates, key=lambda x: x[1])
                if self._can_emit("long_battle_ended", now, cooldown=150.0, lap=lap, dedupe_key=f"flavor_long_battle_{side}_{old_idx}_{lap}"):
                    text = self._choose("long_battle_ended", self.LONG_BATTLE_ENDED_LINES)
                    calls.append(self._make_call("long_battle_ended", text, now=now, lap=lap, dedupe_key=f"flavor_long_battle_{side}_{old_idx}_{lap}", cooldown=150.0, expires=4.0))

        # Lightweight pressure / attack building. Strictly cooled down so it does not
        # compete with existing racecraft tactical calls.
        if not calls and self._allow("RADIO_FLAVOR_ALLOW_PRESSURE_CALLS"):
            if behind_for_position and behind_gap is not None and 1.15 < behind_gap <= 1.6:
                last_gap = self._safe_float(prev_behind.get("last_gap"), None)
                if last_gap is not None and (last_gap - behind_gap) >= 0.20:
                    if self._can_emit("pressure_building", now, cooldown=120.0, lap=lap, dedupe_key=f"flavor_pressure_{lap}"):
                        text = self._choose("pressure_building", self.PRESSURE_BUILDING_LINES)
                        calls.append(self._make_call("pressure_building", text, now=now, lap=lap, dedupe_key=f"flavor_pressure_{lap}", cooldown=120.0, expires=2.5))

        if not calls and self._allow("RADIO_FLAVOR_ALLOW_ATTACK_CALLS"):
            if ahead_for_position and ahead_gap is not None and 1.0 < ahead_gap <= 1.5:
                last_gap = self._safe_float(prev_ahead.get("last_gap"), None)
                if last_gap is not None and (last_gap - ahead_gap) >= 0.20:
                    if self._can_emit("attack_building", now, cooldown=120.0, lap=lap, dedupe_key=f"flavor_attack_{lap}"):
                        text = self._choose("attack_building", self.ATTACK_BUILDING_LINES)
                        calls.append(self._make_call("attack_building", text, now=now, lap=lap, dedupe_key=f"flavor_attack_{lap}", cooldown=120.0, expires=2.5))

        if pos is not None and pos > 0:
            self.last_position = pos
        if cpos is not None and cpos > 0:
            self.last_class_position = cpos
        self.last_seen_lap = lap
        return calls[:1]

    def on_lap_complete(self, context: Dict) -> List[FlavorCall]:
        if not self.enabled():
            self.last_lap_debug = {"enabled": False, "reason": "flavor_disabled"}
            return []
        now = self._safe_float(context.get("now"), time.time()) or time.time()
        lap = self._safe_int(context.get("lap"), None)
        race_lap_index = self._safe_int(context.get("race_lap_index"), lap)
        self._lap_gate(lap)
        valid = bool(context.get("lap_valid", True))
        incidents = context.get("incidents") or []
        incident_count = len(incidents) if isinstance(incidents, (list, tuple)) else self._safe_int(incidents, 0) or 0
        lap_time = self._safe_float(context.get("lap_time_seconds"), None)
        is_race = bool(context.get("is_race"))
        delta = self._safe_int(context.get("position_delta"), 0) or 0
        target_improved = bool(context.get("target_improved"))
        target_streak = self._safe_int(context.get("target_streak"), 0) or 0
        target_turn = str(context.get("target_turn") or "").strip()
        target_status = str(context.get("target_status") or "").strip().lower()
        personal_best = bool(context.get("personal_best"))
        fastest_status = context.get("fastest_status") or {}

        calls: List[FlavorCall] = []
        debug = {
            "enabled": True,
            "lap": lap,
            "race_lap_index": race_lap_index,
            "valid": valid,
            "lap_time": lap_time,
            "is_race": is_race,
            "is_qual": bool(context.get("is_qual")),
            "session_type": str(context.get("session_type") or ""),
            "incidents": incident_count,
            "personal_best": personal_best,
            "fastest": bool(fastest_status.get("is_fastest")) if isinstance(fastest_status, dict) else False,
            "reason": "no_trigger",
        }
        if not valid or not lap_time or lap_time <= 1.0:
            self.last_lap_had_incident = incident_count > 0 or not valid
            debug["reason"] = "invalid_or_missing_lap_time"
            self.last_lap_debug = debug
            return []

        # First valid lap sets a reference but does not get overhyped as a PB.
        previous_session_best = self.session_best_lap
        is_session_best = previous_session_best is not None and lap_time < float(previous_session_best) - 0.010
        debug["previous_session_best"] = previous_session_best
        debug["is_session_best"] = bool(is_session_best)
        if self.session_best_lap is None or lap_time < float(self.session_best_lap) - 0.0005:
            self.session_best_lap = lap_time

        def _try_emit(cat, lines, *, cooldown, dedupe_key, expires=5.0, fmt=None):
            if not self._can_emit(cat, now, cooldown=cooldown, lap=lap, dedupe_key=dedupe_key):
                debug["reason"] = f"{cat}_gated"
                return False
            text = self._choose(cat, lines)
            if fmt:
                text = text.format(**fmt)
            calls.append(self._make_call(cat, text, now=now, lap=lap, dedupe_key=dedupe_key, cooldown=cooldown, expires=expires))
            debug["reason"] = f"emit_{cat}"
            return True

        # Highest-trust, highest-emotion lap line wins. Only one flavor line is
        # returned for a lap so end-lap coaching stays clean.
        if self._allow("RADIO_FLAVOR_ALLOW_FASTEST_LOBBY_CALLS") and isinstance(fastest_status, dict) and bool(fastest_status.get("is_fastest")):
            lines = self.FASTEST_UNCERTAIN_LINES if bool(fastest_status.get("uncertain")) else self.FASTEST_LINES
            _try_emit("fastest_lobby", lines, cooldown=90.0, dedupe_key=f"flavor_fastest_{lap}")
        elif self._allow("RADIO_FLAVOR_ALLOW_PB_CALLS") and personal_best:
            _try_emit("personal_best", self.TRUE_PB_LINES, cooldown=70.0, dedupe_key=f"flavor_true_pb_{lap}")
        elif self._allow("RADIO_FLAVOR_ALLOW_PB_CALLS") and is_session_best:
            lines = self.PB_TARGET_LINES if target_improved else self.PB_LINES
            _try_emit("session_best", lines, cooldown=70.0, dedupe_key=f"flavor_pb_{lap}")
        elif is_race and race_lap_index in {1, 2} and self._allow("RADIO_FLAVOR_ALLOW_OPENING_LAP_CALLS") and incident_count <= 0:
            # Use Valor's analyzed-race-lap index instead of raw iRacing lap number.
            # Some sessions include grid/out-lap semantics that make raw lap numbers
            # start higher than 1, which was hiding the opening-lap flavor.
            if delta and delta > 0:
                _try_emit("clean_opening", self.CLEAN_OPENING_GAIN_LINES, cooldown=9999.0, dedupe_key="flavor_clean_opening", fmt={"delta": delta})
            else:
                _try_emit("clean_opening", self.CLEAN_OPENING_LINES, cooldown=9999.0, dedupe_key="flavor_clean_opening")
        elif self._allow("RADIO_FLAVOR_ALLOW_RECOVERY_CALLS") and self.last_lap_had_incident and incident_count <= 0:
            _try_emit("recovery", self.RECOVERY_LINES, cooldown=120.0, dedupe_key=f"flavor_recovery_{lap}")
        elif self._allow("RADIO_FLAVOR_ALLOW_TARGET_FIXED_CALLS") and target_status in {"passed", "fixed"} and target_turn:
            _try_emit("target_fixed", self.TARGET_FIXED_LINES, cooldown=120.0, dedupe_key=f"flavor_target_fixed_{target_turn}_{lap}")
        elif self._allow("RADIO_FLAVOR_ALLOW_REPEATED_TARGET_MISS_CALLS") and target_status in {"failed", "missed", "maintained"} and target_turn and target_streak >= 2:
            _try_emit("target_repeated_miss", self.REPEATED_TARGET_MISS_LINES, cooldown=150.0, dedupe_key=f"flavor_target_miss_{target_turn}_{lap}")
        elif self._allow("RADIO_FLAVOR_ALLOW_TARGET_STREAK_CALLS") and target_improved and target_streak >= 2 and target_turn:
            _try_emit("target_streak", self.TARGET_STREAK_LINES, cooldown=120.0, dedupe_key=f"flavor_target_{target_turn}_{lap}", fmt={"turn": target_turn})

        if target_turn and target_status:
            self.last_target_status_by_turn[target_turn] = target_status
        self.last_lap_had_incident = incident_count > 0 or not valid
        self.last_lap_num = lap
        self.last_lap_debug = debug
        return calls[:1]

    def on_finish(self, context: Dict) -> Optional[FlavorCall]:
        if not self._allow("RADIO_FLAVOR_ALLOW_FINISH_CALLS"):
            return None
        now = self._safe_float(context.get("now"), time.time()) or time.time()
        position = self._safe_int(context.get("position"), 0) or 0
        start_position = self._safe_int(context.get("start_position"), position) or position
        is_qual = bool(context.get("is_qual"))
        is_race = bool(context.get("is_race"))
        close_pressure = bool(context.get("close_pressure"))
        if position <= 0:
            position = 0
        delta = int(start_position - position) if start_position and position else 0
        lost = abs(delta)

        if is_qual:
            if not self._allow("RADIO_FLAVOR_ALLOW_QUAL_RESULT_CALLS"):
                text = self._choose("qual_finish", self.QUAL_LINES).format(position=position or "--")
            else:
                text = self._build_qual_finish_text(context)
        elif is_race and position == 1:
            lines = self.WIN_CLOSE_LINES if close_pressure else self.WIN_LINES
            text = self._choose("win", lines)
        elif is_race and 2 <= position <= 3:
            if delta >= 2:
                text = self._choose("podium_gain", self.PODIUM_GAIN_LINES).format(position=position, delta=delta)
            else:
                text = self._choose("podium", self.PODIUM_LINES).format(position=position)
        elif is_race and delta >= 3:
            text = self._choose("overperform", self.OVERPERFORM_LINES).format(position=position or "--", delta=delta)
        elif is_race and delta <= -3:
            text = self._choose("underperform", self.UNDERPERFORM_LINES).format(position=position or "--", lost=lost)
        elif is_race:
            text = self._choose("neutral_finish", self.NEUTRAL_FINISH_LINES).format(position=position or "--")
        else:
            text = "Checkered flag."
        category = "qual_finish" if is_qual else "finish"
        dedupe = "flavor_qual_finish_call" if is_qual else "flavor_finish_call"
        return self._make_call(category, text, now=now, lap=None, dedupe_key=dedupe, cooldown=9999.0, expires=30.0, priority=1.0)

    def on_white_flag(self, context: Dict) -> Optional[FlavorCall]:
        if not self._allow("RADIO_FLAVOR_ALLOW_WHITE_FLAG_CALLS") or self.white_flag_called:
            return None
        now = self._safe_float(context.get("now"), time.time()) or time.time()
        if not self._can_emit("white_flag", now, cooldown=9999.0, lap=context.get("lap"), dedupe_key="flavor_white_flag"):
            return None
        behind_gap = self._safe_float(context.get("behind_gap"), None)
        ahead_gap = self._safe_float(context.get("ahead_gap"), None)
        if behind_gap is not None and 0.0 < behind_gap <= 1.2:
            text = self._choose("white_defend", self.WHITE_DEFEND_LINES)
        elif ahead_gap is not None and 0.0 < ahead_gap <= 1.2:
            text = self._choose("white_attack", self.WHITE_ATTACK_LINES)
        else:
            text = self._choose("white", self.WHITE_FLAG_LINES)
        self.white_flag_called = True
        return self._make_call("white_flag", text, now=now, lap=context.get("lap"), dedupe_key="flavor_white_flag", cooldown=9999.0, expires=3.0, priority=1.1)

    def note_yellow_started(self, incident_count: int = 0, now: Optional[float] = None) -> None:
        with self._lock:
            self.yellow_watch_active = True
            self.yellow_watch_started_at = float(now or time.time())
            self.yellow_watch_incidents = int(incident_count or 0)

    def on_yellow_cleared(self, context: Dict) -> Optional[FlavorCall]:
        if not self._allow("RADIO_FLAVOR_ALLOW_INCIDENT_SURVIVAL_CALLS"):
            self.yellow_watch_active = False
            return None
        now = self._safe_float(context.get("now"), time.time()) or time.time()
        if not self.yellow_watch_active:
            return None
        age = now - float(self.yellow_watch_started_at or now)
        self.yellow_watch_active = False
        if age < 2.0 or age > 45.0:
            return None
        current_inc = self._safe_int(context.get("incident_count"), self.yellow_watch_incidents) or 0
        if current_inc > int(self.yellow_watch_incidents or 0):
            return None
        if bool(context.get("on_pit_road")):
            return None
        if not self._can_emit("incident_survived", now, cooldown=120.0, lap=context.get("lap"), dedupe_key=f"flavor_incident_survived_{int(now // 30)}"):
            return None
        text = self._choose("incident_survived", self.INCIDENT_SURVIVED_LINES)
        return self._make_call("incident_survived", text, now=now, lap=context.get("lap"), dedupe_key=f"flavor_incident_survived_{int(now // 30)}", cooldown=120.0, expires=4.0)


# VALOR_TUNE_FLAVOR_EXPANSION_2026_06_23
# Extra earned personality lines. These do not create new telemetry triggers;
# they expand the line banks the existing flavor state machine already uses.
try:
    RadioFlavorEngine.HUNTED_PASS_LINES.extend([
        "That's the pressure point. You built the pass before you showed the nose.",
        "Good hunt. Calm hands, annoying presence, clean finish.",
        "That was racecraft with patience. He made the mistake because you kept asking.",
        "Nice. You didn't hope for the door — you made him open it.",
        "Good move. That result was built two corners ago.",
    ])
    RadioFlavorEngine.QUICK_PASS_LINES.extend([
        "Clean pass. No fireworks, no paperwork.",
        "Nice. Took the road and left the drama behind.",
        "Good move. Keep the lap chart moving forward.",
        "That's tidy. One less problem in front of us.",
    ])
    RadioFlavorEngine.DEFENSE_UNDER_PRESSURE_LINES.extend([
        "He's got pace, not permission.",
        "Good hold. Cover once, exit clean, make him reset.",
        "Defend like an adult: predictable, firm, and annoying.",
        "He still has to solve us. Keep the exits clean.",
        "Make the catch expensive. Do not drive the mirror.",
    ])
    RadioFlavorEngine.DEFENSE_GAP_OPENED_LINES.extend([
        "That's space. Use it, don't spend it.",
        "You made him pay for the question. Now build clean laps.",
        "Pressure handled. The race got quieter because you did the job.",
        "Good defense. He can file the complaint with the lap timer.",
    ])
    RadioFlavorEngine.WIN_LINES.extend([
        "P1. That was built, not found. Bring it home proud.",
        "Winner. Decisions, patience, pace — that's the whole receipt.",
        "P1. The car is coming home first, and the story came with it.",
        "That's the win. Save this one; Film Room is going to have a lot to like.",
    ])
    RadioFlavorEngine.WIN_CLOSE_LINES.extend([
        "P1. He made it loud, and you stayed clean. Proper win.",
        "That's the win under pressure. Last question answered, exits protected.",
        "P1. He had the pressure. You had the race.",
    ])
    RadioFlavorEngine.PODIUM_GAIN_LINES.extend([
        "P{position}, up {delta}. The grid lied; the race told the truth.",
        "P{position}, up {delta}. That is recovery with a trophy attached.",
        "Podium from there is not luck. That's a race built one decision at a time.",
    ])
    RadioFlavorEngine.OVERPERFORM_LINES.extend([
        "P{position}, up {delta}. Quietly excellent is still excellent.",
        "Up {delta}. You turned the grid into a suggestion.",
        "P{position}. The race paid us back because you kept it useful.",
    ])
    RadioFlavorEngine.UNDERPERFORM_LINES.extend([
        "P{position}, down {lost}. Leave the emotion in the cockpit; take the data with us.",
        "Rough finish. Good — now we get useful, not dramatic.",
        "P{position}. That one had a bill. Film Room will show us where it turned.",
    ])
except Exception:
    pass

"""
    # PONG PLAYER EXAMPLE

    HOW TO CONNECT TO HOST AS PLAYER 1
    > python pong-audio-player-no-aubio.py p1 --host_ip HOST_IP --player_ip YOUR_IP

    HOW TO CONNECT TO HOST AS PLAYER 2
    > python pong-audio-player-no-aubio.py p2 --host_ip HOST_IP --player_ip YOUR_IP

    about IP and ports: 127.0.0.1 means your own computer, change it to play across computer under the same network. port numbers are picked to avoid conflits.

    DEBUGGING:
    
    You can type commands to send, such as "setgame 1" to start the game, see the end of this file

"""
import os
import platform
import subprocess
import queue

if platform.system() == "Windows":
    import pyaudiowpatch as pyaudio
else:  # macOS (and Linux)
    import pyaudio

from playsound import playsound
import argparse
import time

from pythonosc import osc_server
from pythonosc import dispatcher
from pythonosc import udp_client

import threading
# speech recognition (default using google, requiring internet, and is very slow; hint: either do not use speech or switch to a local and faster recognizer, such as sphinx)
import speech_recognition as sr
import wave 
import json
import urllib.request
import zipfile
import numpy as np

mode = ''
debug = False
quit = False

host_ip = "127.0.0.1"
host_port_1 = 5005 # you are player 1 if you talk to this port
host_port_2 = 5006
player_1_ip = "127.0.0.1"
player_2_ip = "127.0.0.1"
player_1_port = 5007
player_2_port = 5008

player_ip = "127.0.0.1"
player_port = 0
host_port = 0

low_hz = 0.0
high_hz = 0.0
hum_floor = 0.0

game_running = False
calibrated = False
ball_x = 400.0
ball_y = 225.0
LEVEL_NAMES = {1: "easy", 2: "hard", 3: "insane"}
score_text = "Tied 0"
current_level = 0
speaking_until = 0.0
spoken_words = set()

if __name__ == '__main__' :

    parser = argparse.ArgumentParser(description='Program description')
    parser.add_argument('mode', choices=['p1', 'p2'], help='which player you are: p1 (left) or p2 (right)')
    parser.add_argument('--host_ip', type=str, required=False)
    parser.add_argument('--host_port', type=int, required=False)
    parser.add_argument('--player_ip', type=str, required=False)
    parser.add_argument('--player_port', type=int, required=False)
    parser.add_argument('--debug', action='store_true', help='show debug info')
    parser.add_argument('--low', type=float, required=False, help='lowest hum in Hz, skips calibration if --high is also given')
    parser.add_argument('--high', type=float, required=False, help='highest hum in Hz, skips calibration if --low is also given')
    parser.add_argument('--min_volume', type=float, required=False, help='quietest sound that counts as humming')
    args = parser.parse_args()
    print("> run as " + args.mode)
    mode = args.mode
    if (args.host_ip):
        host_ip = args.host_ip
    if (args.host_port):
        host_port = args.host_port
    if (args.player_ip):
        player_ip = args.player_ip
    if (args.player_port):
        player_port = args.player_port
    if (args.debug):
        debug = True
    if args.low and args.high:
        low_hz = args.low
        high_hz = args.high
    if args.min_volume:
        hum_floor = args.min_volume

# GAME INFO

# functions receiving messages from host
# TODO: add audio output so you know what's going on in the game

def me():
    return 1 if mode == 'p1' else 2

def on_receive_game(address, *args):
    global game_running
    print("> game state: " + str(args[0]))
    # 0: menu, 1: game starts
    if args[0] == 1 and not calibrated:
        client.send_message("/setgame", 0)
        announce("Finish calibrating first", "game")
        return
    game_running = args[0] == 1
    announce("Game on" if game_running else "Menu", "game")

def on_receive_ball(address, *args):
    global ball_x, ball_y
    # print("> ball position: (" + str(args[0]) + ", " + str(args[1]) + ")")
    ball_x = float(args[0])
    ball_y = float(args[1])

def on_receive_paddle(address, *args):
    # print("> paddle position: (" + str(args[0]) + ", " + str(args[1]) + ")")
    pass

def on_receive_hitpaddle(address, *args):
    # example sound
    hit()
    print("> ball hit at paddle " + str(args[0]) )

def on_receive_ballout(address, *args):
    print("> ball went out on left/right side: " + str(args[0]) )
    play_effect(GOAL_FOR if args[0] != me() else GOAL_AGAINST)

def on_receive_ballbounce(address, *args):
    # example sound
    play_effect(TICK if args[0] == 1 else TOCK)
    print("> ball bounced on up/down side: " + str(args[0]) )

def on_receive_scores(address, *args):
    global score_text
    print("> scores now: " + str(args[0]) + " vs. " + str(args[1]))
    mine, theirs = (args[0], args[1]) if me() == 1 else (args[1], args[0])
    if mine == theirs:
        score_text = "Tied %d" % mine
    else:
        score_text = "%d to %d, %s" % (mine, theirs, "you lead" if mine > theirs else "opponent leads")
    announce(score_text, "score")

def on_receive_level(address, *args):
    global current_level
    print("> level now: " + str(args[0]))
    if args[0] != current_level:
        current_level = args[0]
        announce("Level " + LEVEL_NAMES.get(args[0], str(args[0])), "level")

def on_receive_powerup(address, *args):
    print("> powerup now: " + str(args[0]))
    # 1 - freeze p1
    # 2 - freeze p2
    # 3 - adds a big paddle to p1, not use
    # 4 - adds a big paddle to p2, not use
    kind = args[0]
    if kind == 0:
        announce("Power up over", "powerup")
    elif kind in (1, 2):
        announce("You are frozen" if kind == me() else "Opponent frozen", "powerup")
    elif kind in (3, 4):
        announce("Big paddle available, say big" if kind == me() + 2 else "Opponent can use big paddle", "powerup")

def on_receive_p1_bigpaddle(address, *args):
    print("> p1 has a big paddle now")
    # when p1 activates their big paddle
    announce("Big paddle on" if me() == 1 else "Opponent has big paddle")

def on_receive_p2_bigpaddle(address, *args):
    print("> p2 has a big paddle now")
    # when p2 activates their big paddle
    announce("Big paddle on" if me() == 2 else "Opponent has big paddle")

def on_receive_hi(address, *args):
    print("> opponent says hi!")
    announce("Opponent says hi")

dispatcher_player = dispatcher.Dispatcher()
dispatcher_player.map("/hi", on_receive_hi)
dispatcher_player.map("/game", on_receive_game)
dispatcher_player.map("/ball", on_receive_ball)
dispatcher_player.map("/paddle", on_receive_paddle)
dispatcher_player.map("/ballout", on_receive_ballout)
dispatcher_player.map("/ballbounce", on_receive_ballbounce)
dispatcher_player.map("/hitpaddle", on_receive_hitpaddle)
dispatcher_player.map("/scores", on_receive_scores)
dispatcher_player.map("/level", on_receive_level)
dispatcher_player.map("/powerup", on_receive_powerup)
dispatcher_player.map("/p1bigpaddle", on_receive_p1_bigpaddle)
dispatcher_player.map("/p2bigpaddle", on_receive_p2_bigpaddle)
# -------------------------------------#

# CONTROL

# TODO add your audio control so you can play the game eyes free and hands free! add function like "client.send_message()" to control the host game
# We provided two examples to use audio input, but you don't have to use these. You are welcome to use any other library/program, as long as it respects the OSC protocol from our host (which you cannot change)

# example 1: speech recognition functions using google api
# -------------------------------------#
def listen_to_speech():
    global quit
    while not quit:
        # obtain audio from the microphone
        r = sr.Recognizer()
        with sr.Microphone() as source:
            print("[speech recognition] Say something!")
            audio = r.listen(source)
        # recognize speech using Google Speech Recognition
        try:
            # for testing purposes, we're just using the default API key
            # to use another API key, use `r.recognize_google(audio, key="GOOGLE_SPEECH_RECOGNITION_API_KEY")`
            # instead of `r.recognize_google(audio)`
            recog_results = r.recognize_google(audio)
            print("[speech recognition] Google Speech Recognition thinks you said \"" + recog_results + "\"")
            # if recognizing quit and exit then exit the program
            if recog_results == "play" or recog_results == "start":
                print("heard start")
                client.send_message('/setgame', 1)
        except sr.UnknownValueError:
            print("[speech recognition] Google Speech Recognition could not understand audio")
        except sr.RequestError as e:
            print("[speech recognition] Could not request results from Google Speech Recognition service; {0}".format(e))
# -------------------------------------#

def volume_from_sound(frame):
    """Estimate volume of a frame of audio by Returning the RMS amplitude of the audio buffer (called frame in the argument)."""
    return np.sqrt(np.mean(frame**2))

def pitch_from_fft(frame, sample_rate):
    # This solution borrows heavily from code found online, then adapted by Prof. Lopes (to get rid of aubio library, which we used prior to 2025)
    """
    Estimate pitch from a frame of audio using FFT peak detection.
    frame: 1D numpy array of floats (mono audio)
    sample_rate: int
    """

    # Safety check
    if len(frame) == 0:
        return 0.0

    # Windowing to reduce spectral leakage
    window = np.hanning(len(frame))
    windowed = frame * window

    # FFT
    fft = np.fft.rfft(windowed)
    mag = np.abs(fft)

    # Ignore DC and find peak
    mag[0] = 0       # kill DC
    peak_index = np.argmax(mag)

    # If peak is at boundary, no interpolation possible
    if peak_index <= 0 or peak_index >= len(mag) - 1:
        return (peak_index * sample_rate) / len(frame)

    # --- Parabolic interpolation ---
    # Given three magnitude points: left, center, right
    alpha = mag[peak_index - 1]
    beta  = mag[peak_index]
    gamma = mag[peak_index + 1]

    # Parabolic peak offset relative to center index
    p = 0.5 * (alpha - gamma) / (alpha - 2*beta + gamma)

    # Interpolated bin
    true_index = peak_index + p

    # Frequency in Hz
    freq = true_index * sample_rate / len(frame)
    return freq


# example 2: pitch & volume detection
# -------------------------------------#
SAMPLE_RATE = 44100
CHUNK = 1024
PADDLE_TOP = 1
PADDLE_BOTTOM = 450
MIN_HUM_HZ = 60
MAX_HUM_HZ = 1500

# PyAudio object.
p = pyaudio.PyAudio()
# Open stream.
stream = p.open(format=pyaudio.paFloat32,
    channels=1, rate=SAMPLE_RATE, input=True,
    frames_per_buffer=CHUNK)

noise_floor = 0.005
window = np.zeros(CHUNK * 2, dtype=np.float32)

def say_aloud(text):
    global speaking_until, spoken_words
    print("> " + text)
    if platform.system() == "Darwin":
        spoken_words = set(text.lower().replace(",", " ").replace(".", " ").split())
        speaking_until = float("inf")
        try:
            subprocess.run(["say", text], timeout=3 + 0.1 * len(text))
        except subprocess.TimeoutExpired:
            print("> speech timed out")
        speaking_until = time.time() + 1.5

def speak(text):
    announce(text)
    with speech_ready:
        while speech_pending or speech_busy:
            speech_ready.wait()

def read_frame():
    global window
    data = stream.read(CHUNK, exception_on_overflow=False)
    samples = np.frombuffer(data, dtype=np.float32)
    window = np.concatenate((window[CHUNK:], samples))
    try:
        command_audio.put_nowait((np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16).tobytes())
    except queue.Full:
        pass
    return pitch_from_fft(window, SAMPLE_RATE), volume_from_sound(samples)

def record(seconds):
    available = stream.get_read_available()
    if available > 0:
        stream.read(available, exception_on_overflow=False)
    return [read_frame() for _ in range(int(seconds * SAMPLE_RATE / CHUNK))]

def is_hum(pitch, volume):
    return volume > max(noise_floor, hum_floor) and MIN_HUM_HZ < pitch < MAX_HUM_HZ

def hummed_pitch(prompt):
    while True:
        speak(prompt)
        heard = [(pitch, volume) for pitch, volume in record(2.0) if is_hum(pitch, volume)]
        if len(heard) >= 10:
            return float(np.median([pitch for pitch, _ in heard])), float(np.median([volume for _, volume in heard]))
        speak("I did not hear you, try again")

def calibrate():
    global low_hz, high_hz, noise_floor, hum_floor, calibrated
    speak("Calibrating, stay quiet")
    noise = [volume for _, volume in record(1.0)]
    noise_floor = max(float(np.median(noise)) * 4, 0.005)
    while low_hz == 0.0 or high_hz < low_hz * 1.5:
        low_hz, low_volume = hummed_pitch("Hum your lowest note")
        high_hz, high_volume = hummed_pitch("Hum your highest note")
        hum_floor = 0.25 * min(low_volume, high_volume)
        if high_hz < low_hz * 1.5:
            speak("Those notes were too close, try again")
    print("> paddle range: %.0f Hz bottom to %.0f Hz top, noise floor %.4f, hum floor %.4f" % (low_hz, high_hz, noise_floor, hum_floor))
    print("> next time skip calibration with: --low %.0f --high %.0f --min_volume %.4f" % (low_hz, high_hz, hum_floor))
    speak("Ready")
    calibrated = True

EDGE = 0.1

def pitch_to_paddle(pitch):
    position = np.log2(pitch / low_hz) / np.log2(high_hz / low_hz)
    fraction = np.clip((position - EDGE) / (1 - 2 * EDGE), 0.0, 1.0)
    return PADDLE_TOP + (1.0 - fraction) * (PADDLE_BOTTOM - PADDLE_TOP)

def paddle_to_pitch(y):
    fraction = np.clip((PADDLE_BOTTOM - y) / (PADDLE_BOTTOM - PADDLE_TOP), 0.0, 1.0)
    return low_hz * (high_hz / low_hz) ** (EDGE + fraction * (1 - 2 * EDGE))

paddle_target = None

def sense_microphone():
    global paddle_target
    recent = []
    while not quit:
        pitch, volume = read_frame()
        recent = (recent + [pitch])[-5:] if is_hum(pitch, volume) else []
        steady = len(recent) == 5 and 12 * np.log2(max(recent) / min(recent)) < 1.0
        if steady:
            target = pitch_to_paddle(float(np.median(recent)))
            paddle_target = target if paddle_target is None else paddle_target + 0.5 * (target - paddle_target)
        if debug:
            print("pitch %6.1f Hz  volume %.4f  %s  target %s" % (pitch, volume, "steady" if steady else "-     ", "-" if paddle_target is None else int(round(paddle_target))))

def glide_paddle():
    paddle_y = None
    last_sent = None
    while not quit:
        time.sleep(1 / 60)
        if paddle_target is None:
            continue
        paddle_y = paddle_target if paddle_y is None else paddle_y + 0.12 * (paddle_target - paddle_y)
        y = max(PADDLE_TOP, int(round(paddle_y)))
        if y != last_sent:
            client.send_message("/setpaddle", y)
            last_sent = y
# -------------------------------------#

FIELD_WIDTH = 800.0

def make_sound(start_hz, end_hz, seconds, level):
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    freqs = np.linspace(start_hz, end_hz, len(t))
    wave = np.sin(2 * np.pi * np.cumsum(freqs) / SAMPLE_RATE) * np.exp(-4 * t / seconds) * level
    return np.repeat(wave[:, None], 2, axis=1).astype(np.float32)

TICK = make_sound(1600, 1600, 0.05, 0.3)
TOCK = make_sound(250, 250, 0.08, 0.4)
GOAL_FOR = make_sound(500, 1000, 0.4, 0.3)
GOAL_AGAINST = make_sound(800, 300, 0.5, 0.3)

effects = []
effects_lock = threading.Lock()
ball_phase = 0.0

def play_effect(sound):
    with effects_lock:
        effects.append(sound)

def fill_output(in_data, frame_count, time_info, status):
    global ball_phase
    out = np.zeros((frame_count, 2), dtype=np.float32)
    if game_running and low_hz > 0:
        phases = ball_phase + 2 * np.pi * paddle_to_pitch(ball_y) * np.arange(1, frame_count + 1) / SAMPLE_RATE
        ball_phase = phases[-1] % (2 * np.pi)
        x = float(np.clip(ball_x / FIELD_WIDTH, 0.0, 1.0))
        closeness = 1.0 - x if me() == 1 else x
        tone = np.sin(phases) * (0.04 + 0.16 * closeness)
        out[:, 0] = tone * np.cos(x * np.pi / 2)
        out[:, 1] = tone * np.sin(x * np.pi / 2)
    with effects_lock:
        remaining = []
        for sound in effects:
            n = min(len(sound), frame_count)
            out[:n] += sound[:n]
            if len(sound) > frame_count:
                remaining.append(sound[frame_count:])
        effects[:] = remaining
    return (np.clip(out, -1.0, 1.0).tobytes(), pyaudio.paContinue)

output_stream = p.open(format=pyaudio.paFloat32,
    channels=2, rate=SAMPLE_RATE, output=True,
    frames_per_buffer=512, stream_callback=fill_output)

speech_pending = []
speech_busy = False
speech_ready = threading.Condition()

def announce(text, kind=None):
    with speech_ready:
        if kind is not None:
            speech_pending[:] = [item for item in speech_pending if item[1] != kind]
        speech_pending.append((text, kind))
        speech_ready.notify_all()

def speech_worker():
    global speech_busy
    while True:
        with speech_ready:
            while not speech_pending:
                speech_ready.wait()
            text, _ = speech_pending.pop(0)
            speech_busy = True
        say_aloud(text)
        with speech_ready:
            speech_busy = False
            speech_ready.notify_all()

speech_worker_thread = threading.Thread(target=speech_worker, args=())
speech_worker_thread.daemon = True
speech_worker_thread.start()

MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model")
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
COMMAND_WORDS = ["start", "play", "pause", "menu", "easy", "hard", "insane", "hello", "big", "score", "help"]
HELP_TEXT = "Say start, pause, easy, hard, insane, hello, big, or score. Hum to move your paddle."
command_audio = queue.Queue(maxsize=200)

def run_command(word):
    print("> heard: " + word)
    if word in ("start", "play"):
        client.send_message("/setgame", 1)
    elif word in ("pause", "menu"):
        client.send_message("/setgame", 0)
    elif word in ("easy", "hard", "insane"):
        client.send_message("/setlevel", {"easy": 1, "hard": 2, "insane": 3}[word])
    elif word == "hello":
        client.send_message("/hi", 0)
        announce("Hi sent")
    elif word == "big":
        client.send_message("/setbigpaddle", 0)
    elif word == "score":
        announce(score_text)
    elif word == "help":
        announce(HELP_TEXT)

def download_model():
    announce("Downloading speech model, one moment")
    folder = os.path.dirname(MODEL_PATH)
    zip_path = MODEL_PATH + ".zip"
    urllib.request.urlretrieve(MODEL_URL, zip_path)
    with zipfile.ZipFile(zip_path) as archive:
        inner = archive.namelist()[0].split("/")[0]
        archive.extractall(folder)
    os.remove(zip_path)
    os.rename(os.path.join(folder, inner), MODEL_PATH)
    announce("Voice commands ready")

def listen_for_commands():
    if not os.path.isdir(MODEL_PATH):
        try:
            download_model()
        except Exception as e:
            announce("Voice commands are off, the speech model is missing")
            print("> could not download the speech model (" + str(e) + "), download " + MODEL_URL + " and unzip it as a folder named model next to this file")
            return
    from vosk import Model, KaldiRecognizer, SetLogLevel
    SetLogLevel(-1)
    recognizer = KaldiRecognizer(Model(MODEL_PATH), SAMPLE_RATE, json.dumps(COMMAND_WORDS + ["[unk]"]))
    while not quit:
        if recognizer.AcceptWaveform(command_audio.get()):
            for word in json.loads(recognizer.Result()).get("text", "").split():
                if word in COMMAND_WORDS and not (word in spoken_words and time.time() < speaking_until):
                    run_command(word)

# speech recognition thread (hint: google API is very slow, if you want to use speech, you might consider switching to Sphinx!)
# -------------------------------------#
# start a thread to listen to speech
speech_thread = threading.Thread(target=listen_for_commands, args=())
speech_thread.daemon = True
speech_thread.start()

# Play some fun sounds?
# -------------------------------------#
def hit():
    playsound(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'hit.wav'), False)

hit()
# -------------------------------------#

# OSC connection
# -------------------------------------#
# used to send messages to host
if mode == 'p1':
    host_port = host_port_1
if mode == 'p2':
    host_port = host_port_2

if (mode == 'p1') or (mode == 'p2'):
    client = udp_client.SimpleUDPClient(host_ip, host_port)
    print("> connected to server at "+host_ip+":"+str(host_port))

# OSC thread
# -------------------------------------#
# Player OSC port
if mode == 'p1':
    player_port = player_1_port
if mode == 'p2':
    player_port = player_2_port

player_server = osc_server.ThreadingOSCUDPServer((player_ip, player_port), dispatcher_player)
player_server_thread = threading.Thread(target=player_server.serve_forever)
player_server_thread.daemon = True
player_server_thread.start()
# -------------------------------------#
client.send_message("/connect", player_ip)

calibrate()

# pitch & volume detection
# -------------------------------------#
# start a thread to detect pitch and volume
microphone_thread = threading.Thread(target=sense_microphone, args=())
microphone_thread.daemon = True
microphone_thread.start()
glide_thread = threading.Thread(target=glide_paddle, args=())
glide_thread.daemon = True
glide_thread.start()
# -------------------------------------#

# MAIN LOOP
# manual input for debugging
# -------------------------------------#
while True:
    m = input("> send: ")
    cmd = m.split(' ')
    if len(cmd) == 2:
        client.send_message("/"+cmd[0], int(cmd[1]))
    if len(cmd) == 1:
        client.send_message("/"+cmd[0], 0)
    
    # this is how client send messages to server
    # send paddle position 200 (it should be between 0 - 450):
    # client.send_message('/setpaddle', 200)
    # set level to 3:
    # client.send_message('/setlevel', 3)
    # start the game:
    # client.send_message('/setgame', 1)
    # pause the game:
    # client.send_message('/setgame', 0)
    # big paddle if received power up:
    # client.send_message('/setbigpaddle', 0)

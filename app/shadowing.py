"""Shared TTS console; models run in separate worker processes."""
import argparse
from array import array
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import wave

from app_paths import MACOS, projects_path, tts_python
from tts_library import DEFAULT_REFERENCE, MODELS, TTS_ROOT as ROOT, read_reference_voice
SWITCH_MODEL = 10
VOICE_DESIGN_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
VOICE_DESIGN_PRESETS = {
    "Natural": (
        "A young adult male voice with a warm, clear tone and a standard American "
        "English accent. Speak naturally, like a relaxed conversation with a friend."
    ),
    "Slow shadowing": (
        "A young adult male voice with a warm, clear tone and a standard American "
        "English accent. Speak slowly and clearly for an English learner to shadow. "
        "Use a relaxed, conversational delivery with natural intonation and gentle "
        "pauses between phrases. Keep the pronunciation connected and natural."
    ),
    "Young American female": (
        "A young American female voice with a bright, clear tone. Speak casually "
        "with a youthful, friendly energy, like chatting with a friend. Use a "
        "natural conversational pace and relaxed intonation."
    ),
}
VOICE_DESIGN_SETTINGS = ROOT / "QwenTTS" / "voice_design.json"


def load_voice_design_settings():
    default = {"preset": "Slow shadowing",
               "instruction": VOICE_DESIGN_PRESETS["Slow shadowing"]}
    try:
        settings = json.loads(VOICE_DESIGN_SETTINGS.read_text(encoding="utf-8"))
        if (isinstance(settings, dict)
                and settings.get("preset") in (*VOICE_DESIGN_PRESETS, "Custom")
                and isinstance(settings.get("instruction"), str)
                and settings["instruction"].strip()):
            return settings
        print("Invalid VoiceDesign settings. Using Slow shadowing.")
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        print(f"Cannot read VoiceDesign settings: {error}. Using Slow shadowing.")
    return default


def select_voice_design_settings(current):
    print(f"\nVOICE DESIGN\nActive preset: {current['preset']}")
    print(f"Description: {current['instruction']}\n")
    names = list(VOICE_DESIGN_PRESETS)
    for number, name in enumerate(names, 1):
        print(f"{number}. {name}\n   {VOICE_DESIGN_PRESETS[name]}")
    choices = {str(number): name for number, name in enumerate(names, 1)}
    custom_choice = str(len(names) + 1)
    options = "/".join([*choices, custom_choice])
    print(f"{custom_choice}. Custom voice description (voice, accent, pace, emotion)")
    while True:
        choice = input(f"\nChoose [{options}] or press Enter to cancel: ").strip()
        if not choice:
            return current
        if choice in choices:
            name = choices[choice]
            selected = {"preset": name, "instruction": VOICE_DESIGN_PRESETS[name]}
        elif choice == custom_choice:
            instruction = input("Describe the voice and delivery (English recommended): ").strip()
            if not instruction:
                return current
            selected = {"preset": "Custom", "instruction": instruction}
        else:
            print(f"Please choose one of [{options}], or press Enter to cancel.")
            continue
        # Persist only the description; the model is kept loaded while editing.
        try:
            VOICE_DESIGN_SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            temporary = VOICE_DESIGN_SETTINGS.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(selected, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
            temporary.replace(VOICE_DESIGN_SETTINGS)
        except OSError as error:
            print(f"Settings apply to this session only; could not save: {error}")
        return selected




def save_audio(output_root, label, samples, sample_rate):
    day = output_root / datetime.now().strftime("%Y-%m-%d")
    day.mkdir(parents=True, exist_ok=True)
    numbers = []
    for entry in day.iterdir():
        # Continue the shared daily sequence, including any legacy folders.
        name = entry.name if entry.is_dir() else entry.stem
        match = re.fullmatch(r"(\d+)(?:\s*-\s*.+)?", name)
        if match:
            numbers.append(int(match.group(1)))
    number = max(numbers, default=0) + 1
    while True:
        audio = day / f"{number:02d} - {label}.wav"
        try:
            stream = audio.open("xb")
        except FileExistsError:
            number += 1
            continue
        try:
            with stream:
                if isinstance(samples, array):
                    with wave.open(stream, 'wb') as output:
                        output.setparams((1, 2, sample_rate, 0, 'NONE', 'not compressed'))
                        output.writeframes(samples.tobytes())
                else:
                    import soundfile as sf
                    sf.write(stream, samples, sample_rate, format="WAV")
        except BaseException:
            audio.unlink(missing_ok=True)
            raise
        return audio


def selected_reference_id():
    return DEFAULT_REFERENCE


def reference_conditioning(prepare):
    active_id = None
    conditioning = None

    def current():
        nonlocal active_id, conditioning
        voice_id = selected_reference_id()
        if voice_id != active_id:
            voice = read_reference_voice(voice_id)
            print(f"Preparing reference voice: {voice['name']}", flush=True)
            conditioning = prepare(voice)
            active_id = voice_id
        return conditioning

    return current


def qwen_device(torch):
    if MACOS:
        print('Device: CPU', flush=True)
        return dict(device_map='cpu', dtype=torch.float32)
    if not torch.cuda.is_available():
        raise RuntimeError('Qwen3 requires an available CUDA GPU.')
    print(f'GPU: {torch.cuda.get_device_name(0)}', flush=True)
    return dict(device_map='cuda:0', dtype=torch.bfloat16)


def run_worker(key, output_root):
    label, directory = MODELS[key]
    memory_errors = ()
    if key != "higgs":
        import torch

        memory_errors = (torch.cuda.OutOfMemoryError,)
        base = ROOT / directory
        os.environ["HF_HOME"] = str(base / "hf-cache")
        if key in ("qwen3", "qwen3_design"):
            os.environ["PIP_CACHE_DIR"] = str(base / "pip-cache")

    print(f"\nLoading {label}...", flush=True)
    if key == "higgs":
        from higgs_tts import load_higgs

        generate = load_higgs(reference_conditioning)
    elif key == "chatterbox":
        from chatterbox.tts import ChatterboxTTS

        device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"Device: {device}", flush=True)
        model = ChatterboxTTS.from_pretrained(device=device)
        conditioning = reference_conditioning(lambda voice: model.prepare_conditionals(str(voice['audio'])))

        def generate(text):
            conditioning()
            wav = model.generate(text)
            return wav.squeeze().detach().cpu().numpy(), model.sr
    elif key == "qwen3_design":
        from huggingface_hub import snapshot_download
        from qwen_tts import Qwen3TTSModel

        options = qwen_device(torch)
        # Resolve the downloaded snapshot so generation also works offline.
        snapshot = snapshot_download(
            VOICE_DESIGN_MODEL, cache_dir=str(base / "hf-cache" / "hub"),
            local_files_only=True,
        )
        model = Qwen3TTSModel.from_pretrained(
            snapshot, **options,
        )
        design_settings = load_voice_design_settings()

        def generate(text):
            wavs, sr = model.generate_voice_design(
                text=text, language="English", instruct=design_settings["instruction"],
            )
            return wavs[0], sr
    else:
        from qwen_tts import Qwen3TTSModel

        options = qwen_device(torch)
        model = Qwen3TTSModel.from_pretrained(
            "Qwen/Qwen3-TTS-12Hz-1.7B-Base", **options,
        )
        def prepare(voice):
            return model.create_voice_clone_prompt(
                ref_audio=str(voice['audio']), ref_text=voice['transcript'] or None,
                x_vector_only_mode=not voice['transcript'],
            )

        conditioning = reference_conditioning(prepare)

        def generate(text):
            wavs, sr = model.generate_voice_clone(
                text=text, language="English", voice_clone_prompt=conditioning(),
            )
            return wavs[0], sr

    print(f"\n{label} is ready.")
    if key == "qwen3_design":
        print(f"\nActive preset: {design_settings['preset']}")
        print(f"Description: {design_settings['instruction']}")
    print("\nEnter text and press Enter to generate.\n\nCommands:")
    if key == "qwen3_design":
        print("  /config   Select or describe a voice (saved for next time)")
    print("  /model    Switch model\n  /exit     Exit\n", flush=True)
    while True:
        try:
            prompt = label
            if key == "qwen3_design":
                prompt = f"{label} [{design_settings['preset']}]"
            text = input(f"{prompt} > ").strip()
            if key == "qwen3_design" and text.lower() == "/config":
                design_settings = select_voice_design_settings(design_settings)
                print(f"\nActive preset: {design_settings['preset']}")
                print(f"Description: {design_settings['instruction']}\n")
                continue
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if text.lower() == "/model":
            print("Closing model and releasing GPU memory...", flush=True)
            return SWITCH_MODEL
        if text.lower() == "/exit":
            return 0
        if not text:
            continue
        if text.startswith("/"):
            print("Commands: /config, /model, /exit" if key == "qwen3_design"
                  else "Commands: /model or /exit")
            continue
        print("Generating...", flush=True)
        try:
            samples, sample_rate = generate(text)
        except memory_errors:
            print("Not enough GPU memory. Returning to model selection.", flush=True)
            return SWITCH_MODEL
        audio = save_audio(output_root, label, samples, sample_rate)
        print(f"Saved: {audio}\n", flush=True)


def menu(output_root):
    while True:
        choices = {str(number): key for number, key in enumerate(MODELS, 1)}
        options = "\n".join(f"{number}. {MODELS[key][0]}" for number, key in choices.items())
        print(f"\nTTS Shadowing\n{options}\n0. Exit", flush=True)
        try:
            choice = input(f"Choose model [{'/'.join(choices)}/0]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice in ("0", "/exit"):
            return 0
        key = choices.get(choice)
        if key is None:
            print("Please choose an available model.")
            continue
        label, directory = MODELS[key]
        python = tts_python(key)
        if not python.is_file():
            print(f"Python environment missing: {python}")
            continue
        # A separate process preserves incompatible dependencies and releases
        # all CUDA allocations before another model is started.
        environment = os.environ.copy()
        environment.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        process = subprocess.Popen(
            [str(python), "-u", "-B", str(Path(__file__).resolve()),
             "--worker", key, "--output-root", str(output_root)],
            cwd=str(Path(__file__).resolve().parent if key == "higgs" else ROOT), env=environment,
        )
        try:
            code = process.wait()
        except KeyboardInterrupt:
            if process.poll() is None:
                process.terminate()
            process.wait()
            code = SWITCH_MODEL
        if code == 0:
            return 0
        if code != SWITCH_MODEL:
            print(f"{label} stopped with an error ({code}). You can retry or choose another model.")


def main():
    global selected_reference_id
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=MODELS)
    parser.add_argument("--output-root", type=Path, default=projects_path() / "tts")
    parser.add_argument("--reference-voice")
    args = parser.parse_args()
    if args.reference_voice:
        selected_reference_id = lambda: args.reference_voice
    output_root = args.output_root.resolve()
    if args.worker:
        return run_worker(args.worker, output_root)
    return menu(output_root)


if __name__ == "__main__":
    raise SystemExit(main())

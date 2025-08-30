import asyncio
from enum import IntEnum
import json
import re
import sys
import time
import aiohttp

from AoE2ScenarioParser.scenarios.aoe2_de_scenario import AoE2DEScenario
from AoE2ScenarioParser.datasets import effects
from AoE2ScenarioParser.scenarios.aoe2_de_scenario import TriggerManagerDE
from AoE2ScenarioParser.objects.data_objects.effect import Effect
from AoE2ScenarioParser.objects.data_objects.trigger import Trigger

# Max len (These are pure char-by-char lengths, not the actual byte size!
# AoE does not use byte size, but rather length irrespective of the language encoding)
DESCRIPTION_MAX_LEN = 4095
SHORT_DESCRIPTION_MAX_LEN = 240
PLAYER_NAME_MAX_LEN = 28


def exit_with_message(error_str: str, code: int = -1):
    print(error_str)
    sys.exit(code)


def file_exists(file_path: str) -> bool:
    if not file_path:
        return False

    from pathlib import Path

    file = Path(file_path)
    try:
        with file.open("rb") as reader:
            # Try reading one byte
            reader.read(1)

            return True
    except Exception as e:
        print(f"File read failed with error {e}")
        return False


ANGLE_VAR_RE = re.compile(r"<[^<>]*>")  # non-nested <...>


def is_valid_string(s: str) -> bool:
    return isinstance(s, str) and s.strip() != ""


def str_truncate(input: str, max_length_in_bytes: int) -> str:
    """
    Truncates the string if it is above 'max_length' (byte length)
    """
    if input:
        encoded_bytes = input.encode("utf8")
        truncated_bytes = encoded_bytes[:max_length_in_bytes]

        # Ignore the errors, because we might have split the string
        # in the middle of a multi-byte utf8 character
        truncated_string = truncated_bytes.decode("utf8", "ignore")

        return truncated_string

    return input


class AoE2Translator:
    def __init__(self, from_lang_code: str, to_lang_code: str):
        self.from_lang_code = from_lang_code
        self.to_lang_code = to_lang_code
        self.translations_cache: dict[str, dict[str, str]] = {}

    def _split_by_vars(self, s: str) -> list[tuple[str, bool]]:
        """
        Split into [(piece, is_var)], where is_var=True for <...> segments.
        Preserves exact ordering and text.
        """
        parts: list[tuple[str, bool]] = []
        last = 0
        for m in ANGLE_VAR_RE.finditer(s):
            if m.start() > last:
                parts.append((s[last : m.start()], False))  # text before var
            parts.append((m.group(0), True))  # the <...> var itself
            last = m.end()
        if last < len(s):
            parts.append((s[last:], False))  # trailing text
        # If no matches, it's just one non-var part
        if not parts:
            parts.append((s, False))
        return parts

    async def _translate_piece(self, session: aiohttp.ClientSession, text: str) -> str:
        """
        Translate a single text piece with Google Translate (auto -> en).
        """
        if not text:
            return text

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/88.0.4324.104 Safari/537.36"
            )
        }
        params = {
            "client": "gtx",
            "sl": self.from_lang_code,
            "tl": self.to_lang_code,
            "dt": "t",
            "q": text,
        }

        async with session.get(
            "https://translate.googleapis.com/translate_a/single",
            params=params,
            headers=headers,
            timeout=20,
        ) as resp:
            payload = await resp.json()
            # payload format: [[["translated","original",...],...],...]
            return payload[0][0][0]

    async def translate(self, input: str, cache_key: str) -> str:
        """
        Translates strings via Google Translate. Automatically handles <X> variables.
        """
        if not is_valid_string(input):
            return input

        # Full-string cache hit?
        if (
            cache_key in self.translations_cache
            and input in self.translations_cache[cache_key]
        ):
            return self.translations_cache[cache_key][input]

        # Split into text/variable segments
        segments = self._split_by_vars(input)

        # Translate only non-variable segments, preserving order
        try:
            async with aiohttp.ClientSession() as session:
                translated_parts: list[str] = []
                in_call_cache: dict[str, str] = {}

                for piece, is_var in segments:
                    if is_var:
                        translated_parts.append(piece)
                    else:
                        if not piece:
                            translated_parts.append(piece)
                            continue
                        if piece in in_call_cache:
                            translated_parts.append(in_call_cache[piece])
                        else:
                            t = await self._translate_piece(session, piece)
                            in_call_cache[piece] = t
                            translated_parts.append(t)

                output = "".join(translated_parts)

        except Exception as e:
            print(f"translate() failed: {e}")
            return input

        self.translations_cache.setdefault(cache_key, {})[input] = output

        return output

    async def translate_truncate(
        self, input: str, max_length_in_bytes: int, cache_key: str
    ) -> str:
        """
        Same as translate but truncates the string if it is above 'max_length'
        """
        if not is_valid_string(input):
            return input

        output = await self.translate(input, cache_key)
        return str_truncate(output, max_length_in_bytes)

    async def collect_translations(self, scenario: AoE2DEScenario):
        """
        Spawns tasks for all the translations we need to do then stores the
        results in a cache so they can be used later
        """
        print("Caching translations...")

        start_time = time.perf_counter()
        trigger_manager = scenario.trigger_manager
        player_manager = scenario.player_manager
        message_manager = scenario.message_manager
        tasks = []

        if message_manager.hints:
            message_manager.hints = tasks.append(
                self.translate(message_manager.hints, "hints")
            )

        if message_manager.history:
            message_manager.history = tasks.append(
                self.translate(message_manager.history, "history")
            )

        if message_manager.instructions:
            message_manager.instructions = tasks.append(
                self.translate(message_manager.instructions, "instructions")
            )

        if message_manager.loss:
            message_manager.loss = tasks.append(
                self.translate(message_manager.loss, "loss")
            )

        if message_manager.scouts:
            message_manager.scouts = tasks.append(
                self.translate(message_manager.scouts, "scouts")
            )

        if message_manager.victory:
            message_manager.victory = tasks.append(
                self.translate(message_manager.victory, "victory")
            )

        for player in player_manager.players:
            if player.tribe_name:
                tasks.append(self.translate(player.tribe_name, "players"))

        for _, trigger in enumerate(trigger_manager.triggers):
            trigger: Trigger = trigger
            if trigger.short_description != "":
                tasks.append(self.translate(trigger.short_description, "triggers"))

            if trigger.description != "":
                tasks.append(self.translate(trigger.description, "triggers"))

            for effect in trigger.effects:
                if effect_should_translate(effect) and effect.message != "":
                    tasks.append(self.translate(effect.message, "triggers"))

        await asyncio.gather(*tasks)
        end_time = time.perf_counter()
        print(
            f"Finished caching translations! Took: {(end_time-start_time):.6f} seconds"
        )

    def write_translation_cache(self, out_file_path: str):
        json_output = json.dumps(
            self.translations_cache, ensure_ascii=False, indent="  "
        )
        with open(out_file_path, "w", encoding="utf-8") as f:
            f.write(json_output)

    def load_translation_cache(self, file_path: str):
        with open(file_path, "r", encoding="utf-8") as f:
            data = f.read()
            self.translations_cache = json.loads(data)

    def get_from_cache(
        self, type: str, key: str, truncate_to_length_bytes: int | None = None
    ):
        if truncate_to_length_bytes is not None:
            return str_truncate(
                self.translations_cache[type][key], truncate_to_length_bytes
            )

        return self.translations_cache[type][key]


def effect_should_translate(effect: Effect) -> bool:
    """
    Returns 'True' for effects that should be translated
    """
    if (
        effects.EffectId.CHANGE_PLAYER_NAME == effect.effect_type
        or effects.EffectId.DISPLAY_INSTRUCTIONS == effect.effect_type
        or effects.EffectId.CHANGE_TECHNOLOGY_NAME == effect.effect_type
        or effects.EffectId.CHANGE_TECHNOLOGY_DESCRIPTION == effect.effect_type
        or effects.EffectId.CHANGE_OBJECT_DESCRIPTION == effect.effect_type
        or effects.EffectId.DISPLAY_TIMER == effect.effect_type
        or effects.EffectId.SEND_CHAT == effect.effect_type
    ):
        return True

    return False


def effect_message_max_length(effect: Effect) -> int:
    """
    Returns the maximum length in bytes allowed by the game
    """
    if effects.EffectId.CHANGE_PLAYER_NAME == effect.effect_type:
        return 28
    elif (
        effects.EffectId.DISPLAY_INSTRUCTIONS == effect.effect_type
        or effects.EffectId.CHANGE_TECHNOLOGY_NAME == effect.effect_type
        or effects.EffectId.CHANGE_TECHNOLOGY_DESCRIPTION == effect.effect_type
        or effects.EffectId.CHANGE_OBJECT_DESCRIPTION == effect.effect_type
        or effects.EffectId.DISPLAY_TIMER == effect.effect_type
    ):
        return 256
    elif effects.EffectId.SEND_CHAT == effect.effect_type:
        return 64


class Mode(IntEnum):
    Translate = 1
    TranslateWithCache = 2
    GenerateCache = 3


class ErrorCode(IntEnum):
    NotEnoughArgs = -1
    InputFileDoesNotExist = -2
    CacheFileDoesNotExist = -3
    InputFileMissing = -4
    CacheFileMissing = -5
    LanguageCodeMissing = -6


async def main():
    if len(sys.argv) == 1:
        exit_with_message("Scenario path not specified", ErrorCode.NotEnoughArgs)

    to_lang_code = "en"
    mode = Mode.Translate
    input_file = None
    cache_file_path = None
    for arg in sys.argv:
        # Only generate the cache, don't translate
        if arg.startswith("--gen-cache"):
            mode = Mode.GenerateCache
            splits = arg.split("=", 1)
            if len(splits) == 2:
                out_cache_file_path = splits[1]
            else:
                out_cache_file_path = "./output.json"

        elif arg.startswith("--use-cache"):
            mode = Mode.TranslateWithCache
            splits = arg.split("=", 1)
            if len(splits) != 2:
                exit_with_message(
                    f"--use-cache used but no cache file path provided",
                    ErrorCode.CacheFileMissing,
                )

            cache_file_path = splits[1]
            if not file_exists(cache_file_path):
                exit_with_message(
                    f"Cache file {cache_file_path} does not exist",
                    ErrorCode.CacheFileDoesNotExist,
                )

        elif arg.startswith("--to-lang-code"):
            splits = arg.split("=", 1)
            if len(splits) != 2:
                exit_with_message(
                    f"--to-lang-code used but no language code provided",
                    ErrorCode.LanguageCodeMissing,
                )
            to_lang_code = splits[1]

        elif arg.endswith(".aoe2scenario"):
            input_file = arg

    if not input_file:
        exit_with_message("No scenario file provided", ErrorCode.InputFileMissing)

    if not file_exists(input_file):
        exit_with_message(
            f"Unable to read file at path {input_file}", ErrorCode.InputFileDoesNotExist
        )

    start_time = time.perf_counter()
    scenario: AoE2DEScenario = AoE2DEScenario.from_file(input_file)
    end_time = time.perf_counter()

    translator = AoE2Translator("auto", to_lang_code)

    print(f"Parsed scenario in: {(end_time-start_time):.6f} seconds")
    print(f"Translating scenario to '{to_lang_code}'...")

    if mode == Mode.TranslateWithCache:
        translator.load_translation_cache(cache_file_path)
    else:
        await translator.collect_translations(scenario)

    # Just generate the cache
    if mode == Mode.GenerateCache:
        translator.write_translation_cache(out_cache_file_path)
        exit_with_message(f"Written cache file to {out_cache_file_path}")

    print("Translating messages...")
    message_manager = scenario.message_manager

    message_manager.hints = await translator.translate(message_manager.hints, "hints")
    message_manager.history = await translator.translate(
        message_manager.history, "history"
    )
    message_manager.instructions = await translator.translate(
        message_manager.instructions, "instructions"
    )
    message_manager.loss = await translator.translate(message_manager.loss, "loss")
    message_manager.scouts = await translator.translate(
        message_manager.scouts, "scouts"
    )
    message_manager.victory = await translator.translate(
        message_manager.victory, "victory"
    )

    print("Finished translating messages!")

    print("Translating player names...")
    player_manager = scenario.player_manager
    for player in player_manager.players:
        player.tribe_name = await translator.translate_truncate(
            player.tribe_name, PLAYER_NAME_MAX_LEN, "players"
        )
    print("Finished translating player names!")

    trigger_manager = scenario.trigger_manager

    print("Translating triggers...")
    for index, trigger in enumerate(trigger_manager.triggers):
        trigger: Trigger = trigger
        if trigger.short_description != "":
            print(
                f"[{index+1} / {len(trigger_manager.triggers)}]: Translating trigger description (short) '{trigger.short_description}'"
            )
            trigger.short_description = translator.get_from_cache(
                "triggers", trigger.short_description, SHORT_DESCRIPTION_MAX_LEN
            )

        if trigger.description != "":
            print(
                f"[{index+1} / {len(trigger_manager.triggers)}]: Translating trigger description '{trigger.short_description}'"
            )
            trigger.description = translator.get_from_cache(
                "triggers", trigger.description, DESCRIPTION_MAX_LEN
            )

        for effect in trigger.effects:
            if effect_should_translate(effect) and effect.message != "":
                print(
                    f"[{index+1} / {len(trigger_manager.triggers)}]: Translating effect {effects.EffectId(effect.effect_type).name} '{effect.message}'"
                )
                effect.message = translator.get_from_cache(
                    "triggers", effect.message, effect_message_max_length(effect)
                )

        # Add a helpful name for the trigger, for debugging
        if trigger.name == "":
            trigger.name = f"Trigger {index}"

    print("Finished translating triggers!")

    output_file = input_file.replace(".aoe2scenario", "-en.aoe2scenario")

    print(f"Writing to file {output_file}")
    scenario.write_to_file(output_file)

    sys.exit()


if __name__ == "__main__":
    asyncio.run(main())

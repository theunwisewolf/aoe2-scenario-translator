# AoE2 DE Scenario Translator

Translate Age of Empires 2 scenarios to any language.

## Getting Started
Easiest way to setup the project is with poetry:

```shell
# First time only
poetry install

# Enter the virtual env
poetry shell

python main.py path/to/my/scenario.aoe2scenario
```

This will create a new scenario file with the suffix "-en" added: `path/to/my/scenario-en.aoe2scenario`

## More Options

#### Language Code
By default, the program translates the scenario to 'English'. You can control the language using the `--to-lang-code` argument:

```shell
python main.py --to-lang-code=en path/to/my/scenario.aoe2scenario
```

#### Editing Translated Strings
If you want to have more control over the translations, you can first generate a translation cache which is just a "json" file with the orginal text and it's translation:

```shell
python main.py --gen-cache=output.json path/to/my/scenario.aoe2scenario
```

Then you can edit the translations in this file, however you like.
> [!WARNING]
> Do not edit the "keys", only the "values"!

Once you are done, you can then translate the scenario with your updated translations using:

```shell
python main.py --use-cache=output.json path/to/my/scenario.aoe2scenario
```

This will use the cached translations from output.json instead of using google translate.

## What is translated?
- Hints
- Scouts
- Starting Instructions
- Player names
- Triggers
    - Short Description (Objectives displayed on the right side)
    - Description (Objectives display in the 'Objectives' page)
    - Effects
        - 'Change Player Name'
        - 'Display Instructions'
        - 'Change Technology Name'
        - 'Change Technology Description'
        - 'Change Object Description'
        - 'Display Timer'
        - 'Send Chat'
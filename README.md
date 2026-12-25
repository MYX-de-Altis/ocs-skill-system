# OCS Skill System 2.1

**English** | [简体中文](README.zh-CN.md)

[**Download ocs-skills-2.1.zip**](https://github.com/MYX-de-Altis/ocs-skill-system/releases/download/v2.1.0/ocs-skills-2.1.zip) · [Release notes](https://github.com/MYX-de-Altis/ocs-skill-system/releases/tag/v2.1.0) · [MIT License](LICENSE)

OCS Skill System helps a local agent harness plan and review turns in the Operational Combat Series (OCS). Start with a VASSAL save, set the side and permissions, and work from campaign objectives down to individual orders. The harness makes decisions with you. Local scripts read the board, check resources, estimate outcomes and keep the state needed to resume later.

Choose `ocs-skills-2.1.zip` under **Assets**. GitHub's automatic source archives have a different directory layout. The release includes the OCS tools, so you can use your existing agent host without cloning another repository.

## Goal checks in 2.1

Supply optional `goals` in the setup JSON or `data.acceptance.spec` in a visible campaign record. Use the child ID from `bind.item`. The scheduler checks the visible board before asking for a decision. At CLOSE it records evidence and invalidates affected plans. Use `play.py tool R acceptance` to inspect results. Missing observations require review. Goal validation uses Python's `jsonschema` package. See the [worked example](skills/ocs-play/references/setup.md).

The build runs all 47 acceptance checks and the system regression suite against extracted runtime code. Test fixtures stay in the source repository.

## Choose your host

| Host | Project setup | Start |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/skills/) | Open the extracted project. Keep `.agents/skills/` in place. | Ask for `$ocs-play`. |
| [DeepSeek Harness (DSH)](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/skill-filesystem/README.md) | Put `.agents/skills/` at the project root and enable the skill registry and filesystem provider (`@deepseek-ai/dsh-skill` and `@deepseek-ai/dsh-skill-filesystem`). | Ask DSH to use `ocs-play`. |
| [Claude Code](https://code.claude.com/docs/en/skills) | Copy all five `ocs-*` folders from `.agents/skills/` into `.claude/skills/` in your project. Keep the folders side by side. | Run `/ocs-play`. |

For Claude Code, check that `.claude/skills/ocs-play/SKILL.md` exists. Replace `.agents/skills/` with `.claude/skills/` in the commands below when using that copy. The included installer targets `.agents/skills/` only.

## Give the ZIP to your harness

Use a harness that can extract files, read project skills and run local Python commands. Attach the ZIP or give the harness its local path, then paste this prompt.

> Extract ocs-skills-2.1.zip into a new, empty project directory. Preserve the hidden .agents directory. Read .agents/skills/ocs-play/SKILL.md and confirm that all five OCS skills are present. From .agents/skills/ocs-play/scripts, run `python -B play.py --help` and `python -B tools/ocs-decision-harness/tools/cli.py validate`. Report any missing dependencies and stop. Do not open a save or start a turn.

To check the installation yourself, run these commands from the extracted project root.

```sh
python -B .agents/skills/ocs-play/scripts/play.py --help
python -B .agents/skills/ocs-play/scripts/tools/ocs-decision-harness/tools/cli.py validate
```

Expect a list of commands and a JSON report with an empty `problems` array. Neither check needs a game save. If your harness discovers skills only at startup, open the extracted folder as a new project and start a fresh session. You can ask for replies in English. Most bundled skill instructions and examples are in Chinese.

For an existing project, extract the ZIP elsewhere and run `python -B install.py "/path/to/project"` from the extracted folder. The installer copies the five skills into `.agents/skills/` and stops if an installed copy differs. Keep the extracted `init.json` as a template. For an upgrade from 1.0, use a new project folder and keep existing sessions separate.

## Plan your first turn

1. Copy `init.json` to `my-game.json`. Set the game ID, side (`Axis` or `Allied`), turn, first player, directions and intent. The sample delegates campaign goals and direction planning to the harness. Remove `authors` to keep those decisions with the player.
2. Keep `permission` set to `plan_only`. Choose a new private directory for this side and branch. It must not already exist. Store it outside the shared project.
3. Give the harness the paths to your save, configuration and private directory. Replace the sample paths below with your own.

> Use ocs-play 2.1 to initialize a planning session from D:/OCS/input/start.vsav and D:/OCS/input/my-game.json. Store it in D:/OCS/private/axis-T1. Report the side, turn, phase, permissions, warnings and unknowns. Stop after initialization.

Check the summary against the save. When ready, send this in the same session or a new one.

> Use ocs-play 2.1 to begin or continue D:/OCS/private/axis-T1. Follow the stored permissions and stop at the approved endpoint, a player decision or an opponent handoff. Return the proposed orders and unresolved risks in English.

### Command-line equivalent

From the extracted project root, initialize and inspect the session in PowerShell.

```powershell
$play = ".agents/skills/ocs-play/scripts/play.py"
$run = "D:/OCS/private/axis-T1"
python -B $play pack $run "D:/OCS/input/start.vsav" "D:/OCS/input/my-game.json"
python -B $play brief $run
```

Use the status from `brief` to choose one command. Keep the private directory in place after the session starts.

| Status | Command | When to use it |
| --- | --- | --- |
| `PACKED` | `python -B $play begin $run` | Start once after checking the setup. |
| `STARTED` | `python -B $play next $run` | Retrieve the current instruction, including after reopening a chat. |
| `PAUSED` | `python -B $play resume $run` | Resume only when the player lifts the pause. |

### Opponent handoffs

When the current instruction is `WAIT_HANDOFF`, use `python -B $play next $run --wait 300` to wait up to five minutes. A timeout leaves the pending instruction in place. To import a verified batch from the other side, run `python -B $play receive $run "D:/OCS/inbox/verified-batch"`. Automatic reconciliation covers a single batch from the current snapshot in the same phase. Check phase changes, missing batches and track discrepancies separately.

## What ships in the ZIP

The archive includes the five skill directories, their local tools, operating instructions, templates, configuration, `init.json` and `install.py`. It works without a separate harness repository. The scripts do not call external models.

| Skill | Responsibility |
| --- | --- |
| [ocs-play](skills/ocs-play/SKILL.md) | Import a position, manage turn state and enforce approval stops. |
| [ocs-strategy](skills/ocs-strategy/SKILL.md) | Set objectives, organize directions and allocate resources. |
| [ocs-tactics](skills/ocs-tactics/SKILL.md) | Compare actions, estimate costs and prepare orders. |
| [ocs-response](skills/ocs-response/SKILL.md) | Handle pending decisions within the authority delegated to the side. |
| [ocs-review](skills/ocs-review/SKILL.md) | Check outcomes, compare alternatives and review previous decisions. |

## Requirements and limits

- **Planning** uses Python 3.6 or newer. Use a supported Python version and a harness with local file and terminal access.
- **Campaign memory, schema checks and the full test suite** require `jsonschema`. Install it into the same Python environment with `python -m pip install jsonschema`. The optional direction tools use a recent Node.js runtime.
- **Live execution** requires explicit permission, a compatible Windows VASSAL installation, Java tooling, a trusted VMOD, local rules and index, campaign memory or setup data, and a matching sector profile. Native execution covers calibrated areas of Case Blue & GB II 6.22.0. A readable save can still contain unsupported terrain, units or rules.
- **Private data** stays with each player. Supply your own saves, modules and rulebooks. Keep each side's notes and memory separate. There is no background listener or automatic transfer to another player.

See the [setup guide](skills/ocs-play/references/setup.md) and [VASSAL verification guide](skills/ocs-play/references/vsav.md) for execution and handoff details.

## Build and verify from source

The source tree uses `skills/`. The release ZIP places those skills under `.agents/skills/` for discovery. From a source checkout, run the following commands.

```sh
python -B -m unittest test_system test_v2
python -B skills/ocs-play/scripts/tools/ocs-decision-harness/acceptance/test_acceptance.py -v
python -B build.py
```

The build tests a fresh extraction before replacing `ocs-skills-2.1.zip`. It prints the archive's SHA-256 digest. The release notes include the checksum for the published ZIP.

## License

The project code and accompanying documentation are available under the [MIT License](LICENSE). Keep the copyright and permission notice when redistributing copies or substantial portions. Third-party games, modules, rulebooks and trademarks remain the property of their respective owners.

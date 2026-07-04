# Mini-craft : de_dust2 (3 levels)

A first-person voxel ("mini Minecraft") game built with the
[Ursina](https://www.ursinaengine.org/) engine. Three procedurally-built
de_dust2-flavoured worlds with volcanoes, lakes, waterfalls, trees, wandering
sheep and two kinds of hunters trying to kill you.

## Levels

Clear **every sheep and hunter** in a level to advance. Survive all three to win.
Each level rebuilds an entirely new, larger map with its own look and tougher
enemies:

| # | Name          | Map     | Theme                              | Sheep / Hunters |
| - | ------------- | ------- | ---------------------------------- | --------------- |
| 1 | Desert Dust   | 56 × 44 | Bright sandy arena, 1 volcano      | 12 / 7          |
| 2 | Jungle Oasis  | 68 × 52 | Green, lots of water & trees       | 14 / 13         |
| 3 | Volcano Hell  | 80 × 60 | Dark volcanic wasteland, 3 volcanoes | 16 / 19       |

Higher levels also have faster, tougher hunters and more archers. Sky, fog and
ground colour change per level.

**Each level lasts at most 2 minutes** — clear everything sooner to advance, or
the level auto-advances when the timer (shown in the HUD) runs out. Kills score
points (sheep +10, knife hunter +20, archer hunter +30); your level score and
running total are shown on each transition, with a final score on victory.

Can't find the last sheep? Press **`R`** to teleport beside the nearest remaining
target, and dying respawns you next to one too.

## Controls

| Action            | Input            |
| ----------------- | ---------------- |
| Move              | `W` `A` `S` `D`  |
| Look              | Mouse            |
| Jump              | `Space`          |
| **Attack**        | **Left mouse**   |
| **Place a block** | **Right mouse**  |
| Gun / Knife / Bow / Grenade | `1` `2` `3` `4` |
| Cycle weapon      | `Q`              |
| Release / quit    | `Esc`            |

## Weapons

| # | Weapon  | Behaviour                                             |
| - | ------- | ---------------------------------------------------- |
| 1 | Gun     | Instant hit-scan, rapid fire.                        |
| 2 | Knife   | Fast melee swing, short reach.                       |
| 3 | Bow     | Fires an arrow that arcs under gravity and sticks.   |
| 4 | Grenade | Lobbed; explodes after a short fuse for area damage. |

## The world

* Each level is procedurally generated from a fixed seed, so a given level is
  the same every run. Sandstone buildings, scattered crates, and open ground.
* **Volcano(es)** with a glowing crater and **lava that flows down the sides** into
  pools. Lava **hurts anything that stands in it** — you, the sheep and hunters.
* **Water lakes + waterfalls** rendered with generated rippling water textures,
  layered for a sense of depth, plus animated falling sheets, foam and mist.
* **Trees, bushes and rock rubble** scattered across the map for nature.
* **Fall off the edge of the world and you respawn** at the start.
* Light fog for atmosphere; everything uses procedurally-generated textures.

## Enemies

* **Sheep** — harmless wandering targets.
* **Knife hunters** — rush you and slash on contact.
* **Archer hunters** — keep their distance and shoot arrows at you.

Counts and toughness rise each level (see the table above). You have a health bar
(bottom-left) that regenerates slowly. At 0 health you die and respawn in the same
level. Clear all the sheep and hunters to advance.

## Running it

Everything is installed in a **project-local virtual environment** (`./.venv`),
so nothing touches your global Python and deleting this folder reclaims **all**
the disk space.

Double-click **`run.bat`**, or from a terminal:

```powershell
.\.venv\Scripts\python.exe main.py
```

### Recreating everything from scratch

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe make_textures.py   # regenerate textures
.\.venv\Scripts\python.exe make_sounds.py     # regenerate sounds
.\.venv\Scripts\python.exe main.py
```

## Files

| File               | Purpose                                              |
| ------------------ | ---------------------------------------------------- |
| `main.py`          | The whole game (world gen, enemies, weapons, FX).    |
| `make_textures.py` | Generates material textures into `textures/`.        |
| `make_sounds.py`   | Generates sound effects into `sounds/`.              |
| `requirements.txt` | Pinned dependency (`ursina`).                        |
| `run.bat`          | Launch using the local venv.                         |

Tuning knobs live near the top of `main.py`: `WIDTH/HEIGHT` (map size), `SEED`
(layout), and the spawn-count loops for trees, buildings, lakes, sheep and
hunters.

## Cleanup

To remove the game and **every byte** it installed, just delete this folder.
No global packages, no system changes.

<div align="center">

<img src="docs/assets/mark.svg" alt="ProgramGen" width="120" height="120">

# ProgramGen

<!-- generated:slogan -->
**Scalable Environment Construction for Agents That Develop Software from Scratch**
<!-- endgenerated:slogan -->

[Paper](https://arxiv.org/abs/2612.03336) · [Get started](#quickstart) · [Example tasks](#example-tasks) · [Documentation](https://programgen-public-docs.pages.dev/) · [简体中文](README.zh-CN.md)

</div>

<!-- project-intro -->
Build **high-quality, long-horizon coding tasks** from real repositories. In Reverse, agents recreate program behavior; in Forward, they rebuild a repository from a specification. Certified tasks include executable environments and hidden graders for **agentic training and evaluation**.
<!-- endproject-intro -->

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/programgen-overview-mobile.svg">
  <img src="docs/assets/programgen-overview.svg" alt="A real repository becomes a Reverse or Forward task with instructions, an environment and hidden tests." width="880">
</picture>

<!-- section:why-programgen -->
## Why ProgramGen

<!-- generated:advantages -->
- **Two modes, one pipeline.** Forward and Reverse share a pipeline you can extend with new modes.
- **Verified long-horizon tasks.** Tasks must meet strict, configurable acceptance criteria before release.
- **Lower costs for mass production.** Early build checks and resumable runs avoid repeating costly work.
- **Skills that transfer well.** Building from scratch improves bug fixing, feature implementation, and terminal task performance.
<!-- endgenerated:advantages -->

<!-- generated:extension-intro -->
**Reuse the pipeline for new tasks.** New modes can share environment builds, model calls, repairs, certification and concurrent generation. See [Use tasks and extend task modes](docs/en.md#use-tasks-and-extend-task-modes) for ideas and steps.
<!-- endgenerated:extension-intro -->

<!-- section:two-task-modes -->
## Two task modes

| | `reverse` | `forward` |
| --- | --- | --- |
| Agent's goal | Reproduce a program's observable behavior | Rebuild the implementation described by a specification |
| Agent receives | Usage documentation and a black-box reference interface | Specification and a project skeleton with the implementation removed |
| Suitable input | A supported Linux/x86_64 native executable with a usable CLI | A supported repository with runnable tests |
| Output | Harbor, ProgramBench native, or both | Harbor |
| Related capability benchmark | ProgramBench | NL2Repo |
| Start here | [Reverse config](configs/reverse.toml) · [Walkthrough](docs/en.md#generate-a-reverse-task) | [Forward config](configs/forward.toml) · [Quickstart](#quickstart) |

Both modes use Docker and bubblewrap. Reverse additionally needs a supported native
reference, the local toolchain image and Landlock ABI 3+; its walkthrough covers setup.

Reverse Harbor uses a separate reference service; Forward offers no reference
queries during solving. The benchmark names describe related capabilities and are
not mode aliases. [Inputs and language support](docs/en.md#repository-inputs).

<!-- generated:reverse-contract -->
**Reverse tasks require an independent implementation.** Agents learn from the supplied documentation and black-box reference, using any language supported by the offline environment. The submitted source must build `/workspace/executable` through `compile.sh`, without obtaining, copying or delegating to an existing implementation of the target tool.
<!-- endgenerated:reverse-contract -->

<!-- generated:lego-rl-intro -->
[<img src="docs/assets/legorl_emblem.png" alt="Lego-RL" width="48">](https://github.com/LegoX/Lego-RL) **[Lego-RL](https://github.com/LegoX/Lego-RL)** · Our team's agentic RL framework can use ProgramGen's Harbor tasks, environments and verifier rewards for online training in native agent harnesses.
<!-- endgenerated:lego-rl-intro -->

<a id="task-previews"></a>

<!-- section:task-previews -->
## Example tasks

<!-- generated:task-previews -->
| Mode / source | Agent’s task | Task instructions |
| --- | --- | --- |
| `reverse` · [1password/typeshare](https://github.com/1password/typeshare/tree/7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5) | Rebuild the typeshare CLI: query a black-box reference and generate matching type declarations from Rust input. | [Instruction template](docs/previews/reverse/instruction.md) |
| `forward` · [pallets/itsdangerous](https://github.com/pallets/itsdangerous/tree/672971d66a2ef9f85151e53283113f33d642dabd) | Rebuild ItsDangerous from its specification, preserving signing, verification and serialization APIs. | [instruction.md](docs/previews/forward/instruction.md) |

`reverse` example: 262 tests · `forward` example: 297 tests

[Inspect the task](docs/en.md#example-tasks)
<!-- endgenerated:task-previews -->

<!-- section:quickstart -->
## Quickstart

Start with **Forward / Python**. You need Linux/x86_64, Python 3.11+, Git,
Docker with Compose, bubblewrap with user namespaces, and a model service supporting **Anthropic
Messages with tool calls**. Generation uses model calls and container builds.

The repository and website currently require access permission. Use your GitHub
access to clone the repository and the supplied login for the website. Install from source below.

### 1. Install and create a work directory

Run from the directory that will contain `ProgramGen/` and `programgen-work/`.
Install bubblewrap first if needed (`sudo apt-get install bubblewrap` on Ubuntu/Debian),
and check that `docker info` succeeds.

```bash
git clone https://github.com/LegoX/ProgramGen.git
cd ProgramGen
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c tools/tested-constraints.txt -e '.[sdk]'
mkdir -p ../programgen-work
cp configs/forward.toml ../programgen-work/programgen.toml
cd ../programgen-work
```

Reusing a Forward preset from an earlier checkout? See [how to update its configuration](docs/en.md#which-file-to-use).

### 2. Configure the model

Edit these fields in the copied **`programgen-work/programgen.toml`**.
Keep the rest of the preset, including the other fields in `[agent]`.

<!-- generated:model-setup -->
```toml
[agent]
api_base_url = "https://your-api.example/v1"
model = "your-model"
# auth_scheme = "bearer"
```

Use HTTPS for remote services. HTTP is supported on loopback addresses only.
<!-- endgenerated:model-setup -->

Set the model-service key in your shell:

```bash
export ANTHROPIC_API_KEY=your-model-service-key
```

<details>
<summary>Authentication and API compatibility</summary>

Use the service’s exact model identifier. Uncomment `auth_scheme = "bearer"` only
when required by your gateway; the default is `x-api-key`.

`GITHUB_TOKEN` is needed for search and authenticated GitHub access.
An OpenAI Chat Completions-only endpoint does not implement the required protocol.
[Model setup](docs/en.md#3-configure-the-model).

</details>

### 3. Generate and inspect the result

**Working directory: `programgen-work/`.** This repository version has produced a fully certified task in a previous run.

```bash
programgen create --repo pallets/itsdangerous --check
programgen create --repo pallets/itsdangerous \
  --ref 672971d66a2ef9f85151e53283113f33d642dabd
```

`--check` validates configuration; it does not contact the model service or test Docker.
After successful generation, stdout includes the following fields (the path is
illustrative; use the actual `task_dir` printed by your run):

<!-- generated:success-output -->
```json
{"certified": true, "mode": "forward", "status": "promoted", "task_dir": "tasks/.../harbor/pallets__itsdangerous.672971d"}
```
<!-- endgenerated:success-output -->

Open `instruction.md` in the output directory to inspect the assignment. Use the certification status and task path printed by your run.

<details>
<summary>Output structure, certification records and recovery</summary>

The core files in that task directory are:

<!-- generated:core-output -->
```text
TASK/                      # the printed task_dir
  instruction.md           # the agent's assignment
  task.toml                # resources and runtime settings
  environment/             # starting environment and build materials
  tests/test.sh            # private verifier entry point
  solution/                # private reference materials
```
<!-- endgenerated:core-output -->

Read `instruction.md` to understand the assignment. The runner must keep hidden tests and reference
solutions out of the solving agent's view. Both `create` and `produce` record accepted tasks in
`promoted.jsonl` under the output root. **Promote writes a certified local result; it
does not upload the task.** Check the certification status as well as the task directory.

Allow tens of minutes or longer, depending on the repository and service. A candidate
can fail its quality checks. Keep `.programgen/`, address the reported cause and rerun
the original generation command with `--resume`.
[Read the output](docs/en.md#outputs-and-recovery) · [Generate a Reverse task](docs/en.md#generate-a-reverse-task).

</details>

<!-- section:from-one-task-to-a-dataset -->
## From one task to a dataset

In `programgen-work/`, using the configured Forward preset:

```bash
cp ../ProgramGen/examples/candidate.jsonl candidates.jsonl
programgen produce --check
programgen produce
```

The input contains **ten candidates per mode**; the preset selects the mode to process.
`[produce].workers` sets local task concurrency. Certified tasks are recorded in
`tasks/promoted.jsonl`. Running the command again checks existing results, skips
complete certified tasks and continues unfinished work.

`programgen search` discovers new inputs and replaces its configured candidate file.
The [larger input list](examples/candidates.full.jsonl) contains candidates, not certified tasks.
[Search and batch generation](docs/en.md#batch-generation).

<!-- section:how-quality-is-checked -->
## How quality is checked

<!-- generated:quality-summary -->
- **Reverse:** check generated tests against the real program, repeated runs and 8 simple programs used as incorrect answers. Require at least 200 scored tests across 8 behavior categories.
- **Forward:** run repository tests, check the specification and required APIs, then verify the reference implementation in the final environment.
- Both modes check source isolation and score reference and incorrect submissions before accepting a task.
<!-- endgenerated:quality-summary -->

`create` and `produce` require full certification. [Quality requirements and what they check](docs/en.md#quality-and-verification).

<!-- section:use-generated-tasks -->
## Use tasks and extend task modes

<!-- generated:harbor-runtime -->
New tasks from both modes include their runtime configuration and can run directly in Harbor to collect agent trajectories and rewards for agentic training.

Example with Docker and Compose, Terminus-2 and an Anthropic model: after installing Harbor and configuring model credentials, run `harbor run -p /path/to/task -a terminus-2 -m anthropic/your-model`. Adjust the task path, agent and model to your setup.

For a custom model gateway, add `--ak api_base=https://your-api.example` to this Terminus-2 example. `--ak` passes an option to the agent; `api_base` specifies the model API base URL, directing requests to your gateway. Replace the URL with your service's address, or omit this option when using the provider's default endpoint. Connection options may differ for other agents.
<!-- endgenerated:harbor-runtime -->

<!-- generated:lego-rl-training -->
[<img src="docs/assets/legorl_emblem.png" alt="Lego-RL" width="32">](https://github.com/LegoX/Lego-RL) **Train with [Lego-RL](https://github.com/LegoX/Lego-RL).** ProgramGen builds and certifies tasks; Lego-RL executes them through Harbor and trains agents online in their native harnesses using the task verifier's rewards. Add the generated tasks to a [training index](https://lego-rl.pages.dev/docs/data/task-index), then configure the harness, model and compute resources using the [training guide](https://lego-rl.pages.dev/docs/training-run/training).
<!-- endgenerated:lego-rl-training -->

<!-- generated:extension-summary -->
The shared pipeline provides a starting point for **cross-language reconstruction, feature development, performance optimization and stateful service reconstruction**. Each needs its own task logic and verification rules. These are proposed extensions; the available modes are `reverse` and `forward`.
<!-- endgenerated:extension-summary -->

[Extension directions and requirements](docs/en.md#task-directions-to-build-on) · [Core structure and adding a mode](docs/en.md#core-source-layout).

<!-- section:supported-repositories-and-next-steps -->
## Support and next steps

- **Reverse:** supported Linux/x86_64 native executables, typically Go, Rust or C/C++. Interpreted entrypoints and private runtime bundles cannot be promoted. The Docker host needs Landlock ABI 3+ (Linux 6.2+ with Landlock enabled).
- **Forward:** Python, Go, Rust, JavaScript, TypeScript, Java and C/C++ adapters. Dependencies and build/test workflows still need to be compatible; arbitrary repositories are not guaranteed.
- [Configuration and budgets](docs/en.md#configuration-and-budgets) · [Troubleshooting](docs/en.md#troubleshooting) · [Contributing](CONTRIBUTING.md).

<!-- section:citation -->
## Citation

If you use ProgramGen, please cite [our paper](https://arxiv.org/abs/2612.03336):

```bibtex
@misc{xiong2026programgen,
      title={ProgramGen: Scalable Environment Construction for Long-Horizon Coding Agents},
      author={Conghao Xiong and Chaofan Tao and Jierun Chen and Yuxin Jiang and Ruoyu Wang and Sidi Yang and Xiao-Hui Li and Lifeng Shang and Hao Chen and Joseph J. Y. Sung and Haoli Bai and Irwin King},
      year={2026},
      eprint={2612.03336},
      archivePrefix={arXiv},
      primaryClass={cs.SE},
      url={https://arxiv.org/abs/2612.03336},
}
```

<!-- section:license -->
## License

ProgramGen's own code is licensed under [Apache-2.0](LICENSE). Third-party code,
source repositories and task materials retain their applicable licenses.

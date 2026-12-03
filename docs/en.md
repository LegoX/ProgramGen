# ProgramGen user guide

<!-- generated:slogan -->
**Scalable Environment Construction for Agents That Develop Software from Scratch**
<!-- endgenerated:slogan -->

[简体中文](zh-CN.md) · [Project overview](../README.md) · [Website](https://programgen-public-docs.pages.dev/guide/)

<!-- section:contents -->
## Contents

- [Understand ProgramGen](#understand-programgen)
- [Your first task](#your-first-task)
- [Example tasks](#example-tasks)
- [Repository inputs](#repository-inputs)
- [Configuration and budgets](#configuration-and-budgets)
- [Outputs and recovery](#outputs-and-recovery)
- [Use tasks and extend task modes](#use-tasks-and-extend-task-modes)
- [Troubleshooting](#troubleshooting)

<!-- section:understand-programgen -->
## Understand ProgramGen

ProgramGen builds **high-quality, long-horizon coding tasks** from real repositories.
Agents recreate program behavior or implement a repository from its specification,
working through planning, coding, building and debugging. Certified tasks include
an executable environment and hidden grader for agentic training and evaluation.
Both modes export Harbor; Reverse also supports ProgramBench native output.

<!-- section:what-the-pipeline-contributes -->
### What the pipeline contributes

<!-- generated:advantages -->
- **Two modes, one pipeline.** Forward and Reverse share a pipeline you can extend with new modes.
- **Verified long-horizon tasks.** Tasks must meet strict, configurable acceptance criteria before release.
- **Lower costs for mass production.** Early build checks and resumable runs avoid repeating costly work.
- **Skills that transfer well.** Building from scratch improves bug fixing, feature implementation, and terminal task performance.
<!-- endgenerated:advantages -->

<!-- generated:extension-intro -->
**Reuse the pipeline for new tasks.** New modes can share environment builds, model calls, repairs, certification and concurrent generation. See [Use tasks and extend task modes](#use-tasks-and-extend-task-modes) for ideas and steps.
<!-- endgenerated:extension-intro -->

<!-- section:from-repository-to-publication -->
### From repository to finished task

Both modes check the repository and build its environment, generate the task,
try repairs based on check results, then complete certification.

```text
reverse
  build reference → observe behavior → generate and validate behavior tests
  → prepare usage docs → assemble task → certify and save

forward
  build environment → run repository tests → write feature/API specification
  → remove implementation → verify reference offline → certify and save
```

Reverse uses reference runs and incorrect-program controls to improve tests.
Forward reviews each feature description and fills gaps in required APIs.
Repairs have an attempt limit; failed runs retain their reason and state, and quality requirements stay the same.

<!-- section:choose-a-mode -->
### Choose a mode

| | `reverse` | `forward` |
| --- | --- | --- |
| Solving objective | Reproduce a program's externally observable behavior | Reconstruct the implementation described by a repository specification |
| Agent context | Usage documentation with implementation details removed, starting files and a black-box reference interface | Complete specification and a project skeleton with the implementation removed |
| Reference basis | The built executable at the fixed commit | The original implementation, restored from a reference patch for verification |
| Hidden tests | Generated behavioral tests checked against the real program | Repository tests run on the reference, plus API, import-path and signature requirements |
| Output | Harbor, ProgramBench native, or both | Harbor |
| Good inputs | Programs with a usable CLI/executable and documented behavior | Libraries or programs with runnable tests and describable capabilities |

<!-- section:reverse-learn-behavior-implement-the-program -->
#### Reverse: learn behavior, implement the program

For example, an agent can query a reference CLI, read its usage documentation,
and implement a replacement. In the Harbor layout the real reference runs in a
separate oracle container. `/reference/executable` is a client, not the real binary.
The hidden verifier evaluates the submitted implementation.

<!-- generated:reverse-contract -->
**Reverse tasks require an independent implementation.** Agents learn from the supplied documentation and black-box reference, using any language supported by the offline environment. The submitted source must build `/workspace/executable` through `compile.sh`, without obtaining, copying or delegating to an existing implementation of the target tool.
<!-- endgenerated:reverse-contract -->

<!-- section:forward-read-the-specification-rebuild-the-repository -->
#### Forward: read the specification, rebuild the repository

For example, an agent reconstructs a Python library's public API from a generated
specification. The starting project retains the required skeleton and environment,
with the target implementation removed. The original repository tests are hidden;
the original implementation is available only to the reference/verifier roles.
There are no reference queries while solving.

The only built-in mode names are `reverse` and `forward`. ProgramBench and NL2Repo
are benchmarks for reverse and forward engineering abilities, respectively, not
mode aliases. The direction describes the solving task; generation still starts
from a real repository.

<!-- generated:lego-rl-intro -->
[<img src="assets/legorl_emblem.png" alt="Lego-RL" width="48">](https://github.com/LegoX/Lego-RL) **[Lego-RL](https://github.com/LegoX/Lego-RL)** · Our team's agentic RL framework can use ProgramGen's Harbor tasks, environments and verifier rewards for online training in native agent harnesses.
<!-- endgenerated:lego-rl-intro -->

<!-- section:your-first-task -->
## Your first task

This preview currently requires GitHub repository access and the website login supplied to you.
Install from source below, then choose a mode preset.

Start with the fixed **Forward/Python** example below: prepare resources, configure
the model, run generation, then check the certified output.

<!-- section:1-prepare-the-machine -->
### 1. Prepare the machine

Use **Linux/x86_64, Python 3.11+, Git, Docker with Compose and bubblewrap** with unprivileged
user namespaces enabled. On Ubuntu/Debian, install bubblewrap with
`sudo apt-get install bubblewrap`; your user must be able to access Docker.
The generation model service must support **Anthropic Messages with tool calls**.
Builds need access to GitHub, dependency sources and container registries.
Reverse additionally needs Landlock ABI 3+ on the Docker host (Linux 6.2+ with
Landlock enabled). See [supported inputs](#supported-languages-and-build-requirements).

Check the local tools:

```bash
python3 --version
git --version
docker info
```

CPU, memory and disk needs depend on the input. Start with one task; lower batch
workers on a small machine. Two concurrent 4-CPU/8-GiB jobs need additional room
for image builds, verification and the host. Repositories with large native builds
may need larger limits. Some reference programs also require host runtime tools
such as Go when their observable behavior invokes those tools.

<!-- section:2-install-and-create-a-work-directory -->
### 2. Install and create a work directory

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

The `[sdk]` extra includes the optional Claude Code SDK runner. Models with
non-Claude names use the built-in Messages runner when an endpoint is configured.
This installation provides both runners.

Keep task work in a separate directory outside the ProgramGen checkout. Some
reference programs inspect Git metadata; a separate workspace prevents them from
reading ProgramGen's repository state.
The paths below assume this sibling `ProgramGen/` and `programgen-work/` layout.

<!-- section:3-configure-the-model -->
### 3. Configure the model

Edit these fields in `programgen.toml`:

<!-- generated:model-setup -->
```toml
[agent]
api_base_url = "https://your-api.example/v1"
model = "your-model"
# auth_scheme = "bearer"
```

Use HTTPS for remote services. HTTP is supported on loopback addresses only.
<!-- endgenerated:model-setup -->

Keep the remaining preset sections. The address may include a trailing `/v1`;
use the exact model identifier from your service. Set credentials in your shell:

```bash
export ANTHROPIC_API_KEY=your-model-service-key
# Required for search; usually unnecessary for cloning a public input repository.
export GITHUB_TOKEN=your-github-token
```

The default authentication scheme is `x-api-key`. Uncomment `auth_scheme = "bearer"`
if your gateway requires Bearer authentication. Check that your service supports Messages and tool calls as well as accepting your API key.

<!-- section:4-generate-a-forward-task -->
### Generate a forward task

The following fixed Python input has passed full certification in an earlier run.
Each newly generated task must pass its own build and verification checks.

```bash
programgen create --repo pallets/itsdangerous --check
programgen create --repo pallets/itsdangerous \
  --ref 672971d66a2ef9f85151e53283113f33d642dabd
```

`--check` validates the configuration that generation will use. It does not contact GitHub or the
model service, test Docker availability, or certify a task. Real generation runs
startup preflight, builds the environment, runs tests and records their results, writes the specification,
and runs the full verification process with the task's own grader.

On success, stdout contains JSON with `task_dir`, `mode` and `"certified": true`.
Use the printed path. With this Harbor configuration, it is under the configured `tasks/` directory. Progress goes to stderr. A failure prints a concrete reason
and exits nonzero; an earlier successful example is not a guarantee for every run.

<!-- section:inspect-your-first-task -->
### Inspect the successful task

Stay in **`programgen-work/`**. The successful command prints a JSON object with
these fields (the path below is illustrative):

<!-- generated:success-output -->
```json
{"certified": true, "mode": "forward", "status": "promoted", "task_dir": "tasks/.../harbor/pallets__itsdangerous.672971d"}
```
<!-- endgenerated:success-output -->

Copy the actual `task_dir` into a shell variable. Then inspect the instruction and settings:

```bash
TASK_DIR="/absolute/path/from/task_dir"
export TASK_DIR
head -n 35 "$TASK_DIR/instruction.md"
cat "$TASK_DIR/task.toml"
```

`instruction.md` is what the solving agent reads. `task.toml` describes resources
and environments. The runner keeps hidden tests and reference solutions private. The solving agent
receives the public instruction and workspace.
[Run this task with Harbor](#collect-trajectories-with-harbor).

Both `create` and `produce` publish certified results to `promoted.jsonl` under
their output root. Promote writes a certified local result; it does not upload the task.
Use the printed path and check the reported certification status.


<!-- section:5-try-reverse -->
### Generate a reverse task

The following fixed Rust input has passed full certification in an earlier run.
Each newly generated task must pass its own build and verification checks.
From `programgen-work/`, copy the Reverse preset and build its toolchain once:

```bash
cp ../ProgramGen/configs/reverse.toml reverse.toml
(cd ../ProgramGen && docker build -t programgen-toolchain:local -f tools/images/Dockerfile .)
```

Following the model setup above, configure `reverse.toml` with your endpoint,
model name and authentication. Then run:

```bash
programgen create --config reverse.toml --repo 1password/typeshare \
  --ref 7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5 --binary typeshare --check
programgen create --config reverse.toml --repo 1password/typeshare \
  --ref 7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5 --binary typeshare
```

`binary` selects the executable build target; this preset exports Harbor tasks.
`--check` validates settings without testing Docker or the model service. Real
generation builds the reference, generates and validates behavioral tests,
prepares usage documentation, and runs the full verification process with the task's own grader.
The Docker host needs Landlock ABI 3+.

On success, stdout contains JSON with `task_dir`, `mode` and `"certified": true`.
Use the printed path. Progress goes to stderr. A failure prints a concrete reason
and exits nonzero; an earlier successful example is not a guarantee for every run.

<a id="task-previews"></a>

<!-- section:task-previews -->
## Example tasks

<!-- generated:task-previews -->
Explore the agent’s assignment, core output files and recorded checks for two example tasks.

<!-- section:reverse-task-example -->
### Reverse mode: 1password/typeshare

Rebuild the typeshare CLI by reading its documentation and querying an isolated reference service. Submit an implementation built by compile.sh; hidden tests check the resulting behavior.

**Behavior example:** Turn annotated Rust data structures into type declarations for other languages, preserving the documented command-line behavior. In Harbor, /reference/executable is a service client; the real reference binary stays outside the agent container.

Source repository: [1password/typeshare](https://github.com/1password/typeshare/tree/7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5)

[Instruction template](previews/reverse/instruction.md) · [Inspect example task.toml](previews/reverse/task.toml)

**Core output files**

````text
1password__typeshare.7d3189c/
  instruction.md
  task.toml
  environment/
  tests/test.sh
  solution/
````

**Recorded task checks**

| Check | Result |
| --- | --- |
| Tests | 262 |
| Behavior categories used for scoring | 10 |
| Reference-service parity | 1.0 |
| Reference implementation score | 1.0 |
| Reference score on repeat run | 1.0 |
| Empty implementation | 0.0 |
| Copied-reference submission | 0.0 |

These scores validate this task; they are not model benchmark results. The observed empty-implementation score does not change the acceptance rule described in the quality section.

Task files associated with these recorded checks: [Instruction used for these checks](previews/reverse/certified-instruction.md).

<!-- section:forward-task-example -->
### Forward mode: pallets/itsdangerous

Rebuild the ItsDangerous signing library from its specification and public skeleton, preserving the public Python API and passing hidden repository tests.

**Behavior example:** Signing and verifying data should recover the original value; tampered values should be rejected. Reconstruct signing, serialization and expiry behavior with compatible Python APIs.

Source repository: [pallets/itsdangerous](https://github.com/pallets/itsdangerous/tree/672971d66a2ef9f85151e53283113f33d642dabd)

[Read instruction.md](previews/forward/instruction.md) · [Inspect example task.toml](previews/forward/task.toml)

**Core output files**

````text
pallets__itsdangerous.672971d/
  instruction.md
  task.toml
  environment/
  tests/test.sh
  solution/
````

**Recorded task checks**

| Check | Result |
| --- | --- |
| Tests | 297 |
| Words in the specification | 11569 |
| Reference implementation score | 1.0 |
| Reference score on repeat run | 1.0 |
| Empty implementation | 0.0 |

These scores validate this task; they are not model benchmark results. The observed empty-implementation score does not change the acceptance rule described in the quality section.

instruction.md gives the assignment; task.toml describes resources and environments; environment/ contains setup files; tests/test.sh runs hidden grading; solution/ contains the private reference solution.
<!-- endgenerated:task-previews -->

<!-- section:repository-inputs -->
## Repository inputs

<!-- section:supported-languages-and-build-contracts -->
### Supported languages and build requirements

| Language/ecosystem | Reverse default support | Forward support |
| --- | --- | --- |
| Python | Interpreted entrypoints cannot be promoted | Python installation requirements and pytest results |
| Go | Executable package target | Go tests and declared toolchain/module dependencies |
| Rust | Cargo executable target | Cargo tests and declared toolchain/dependencies |
| JavaScript / TypeScript | Interpreted entrypoints cannot be promoted | Node runtime, supported test commands and required builds |
| Java | Maven/Gradle are not accepted by the default reverse buildability gate | Maven/Gradle wrappers, JDK selection and JUnit reports |
| C / C++ | Native executables built with supported CMake/Make/Autotools workflows | Native build/test adapters, including mixed C/C++ projects |

Reverse checks the actual executable before accepting a task: a Linux/x86_64 ELF executable with
no private runtime bundle, custom loader/search path or embedded interpreter;
dynamic dependencies are limited to the system C/C++ runtime. Other libraries
and runtime adapters are not yet certified. An ELF file must also pass the isolation checks. Agents may still implement their answers in any available language.
Programs exposing arbitrary in-process plugins or implementation introspection
need a dedicated adapter; generic support for those interfaces is not claimed.

The Harbor oracle runs reference calls under another UID with execute-only file
permissions and Landlock. It accepts at most four concurrent requests, 8 MiB of
stdin and 16 MiB per output stream, with a 60-second execution limit. Exceeding a
limit returns an explicit failure. The ProgramBench native image uses execute-only
reference permissions and a non-root agent without package-manager escalation;
run it without internet and do not override its user or mount private task files.

A certificate records the implementation and verification policy used for that run.
The example tasks identify their version and certification date. If a task was
certified under an older isolation policy, verify it again or generate a new task
before using it under the current requirements.

Support has three levels: a language adapter defines how to build and test; a real
container example exercises those steps; a promoted task also passes specification
and quality checks. The following examples have been recorded:

| Language | Real container fixture | Repository-level acceptance recorded |
| --- | --- | --- |
| Python | Forward environment repair | Forward `itsdangerous` (public preview) |
| Go | Forward environment repair | Forward `BurntSushi/toml` |
| Rust | Forward environment repair | Reverse `typeshare` (public preview) |
| JavaScript / TypeScript | Forward fixtures for both | No promoted repository example listed here |
| Java | Forward environment repair | No promoted repository example listed here |
| C / C++ | Forward fixtures for both | No promoted repository example listed here |

These are specific recorded cases, not per-language success-rate estimates.

Language support does not guarantee every repository works. Declared runtime versions,
dependencies, executable discovery and test reporting still have to be compatible.
Arbitrary languages, arbitrary monorepos and service-dependent tests are not
promised. Python has the most detailed repository analysis and a measured coverage requirement;
other languages do not have that Python coverage guarantee.

Runtime selection follows repository declarations. The default version table includes
Python 3.10–3.13, Node 18/20/22 and Java 8/11/17/21; Rust and Go follow supported
declared toolchains. These are task runtimes, separate from ProgramGen's host
Python requirement. Conflicting or unsupported version pins fail explicitly.
Use `[runtime_matrix]` to change available runtime versions. Adding a new language also requires a compatible adapter.

<!-- section:candidate-files -->
### Candidate files

`examples/candidate.jsonl` contains ten distinct inputs per mode. It is a list of
repositories to process, not a set of already generated tasks. To use it:

```bash
cp ../ProgramGen/examples/candidate.jsonl candidates.jsonl
```

Each JSONL line is one object. Use an immutable full 40-character commit:

```json
{"repo":"pallets/itsdangerous","commit":"672971d66a2ef9f85151e53283113f33d642dabd","mode":"forward"}
{"repo":"1password/typeshare","commit":"7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5","mode":"reverse","binary":"typeshare"}
```

`repo` and `commit` are required for batch inputs. If `mode` is omitted, the producer
uses its configured mode. `binary` is optional but often useful for reverse;
a root Go package commonly uses `"binary":"."`.

`examples/candidates.full.jsonl` is a larger exported input list. Its format matches
the small example. The small list is preferable for first runs. Both lists contain candidates that still need to pass generation and quality checks.

JSON arrays, gzip JSONL, the input fields `repo_key`/`commit_sha`, and read-only
Hugging Face input manifests are also accepted. Manifest loading checks recorded row
counts and hashes. Generation runs locally; manifest support does not add distributed shard scheduling.
The export helper is [tools/collect_candidates.py](../tools/collect_candidates.py).

<!-- section:batch-generation -->
### Batch generation

<!-- section:process-the-example-list -->
#### Process the example list

From the configured `programgen-work` directory:

```bash
cp ../ProgramGen/examples/candidate.jsonl candidates.jsonl
programgen produce --check
programgen produce
```

The forward preset selects its ten rows. To process the other mode:

```bash
programgen produce --config reverse.toml --check
programgen produce --config reverse.toml
```

`produce --check` validates input records and the configuration that generation will use without
model calls, cloning or builds. Actual production performs environment preflight.
A candidate rejected during building or quality checks does not stop the rest of the batch.

<!-- section:search-for-new-inputs -->
#### Search for new inputs

```bash
programgen search --check
programgen search
```

Search uses `[search].query` and `limit`, resolves fixed commits and writes the
configured candidate file. It **replaces that file**. To preserve example inputs,
change `[search].output`, then set `[produce].candidates` to that new path.
Searching finds candidates; it does not prove that they build or pass task checks.

<!-- section:run-both-modes-in-one-batch -->
#### Run both modes in one batch

In `programgen.toml`, replace the existing `modes` entry with:

```toml
[produce]
modes = ["reverse", "forward"]
```

Retain the other `[produce]` fields and build the reverse toolchain first.
Each mode uses its own default quality settings. Values explicitly set in the
shared configuration override those defaults. For separate settings per mode, add this entry to
the same table instead of duplicating the table:

```toml
create_configs = {reverse = "reverse.toml", forward = "forward.toml"}
```

First create both files in your work directory and configure the endpoint and model
in each file:

```bash
cp ../ProgramGen/configs/reverse.toml reverse.toml
cp ../ProgramGen/configs/forward.toml forward.toml
```

Those two paths are relative to the configuration file used by `produce`. Both files must declare
the matching modes. The preset paths, shared settings and candidate modes are checked
by `produce --check`. All execution is on this node; there is no cross-node shard scheduler.

<!-- section:command-options-at-a-glance -->
#### Command options at a glance

| Command | Common options |
| --- | --- |
| `search` | `--config PATH`, `--check`, `--token-file PATH` |
| `create` | `--config PATH`, `--repo OWNER/NAME`, `--ref SHA`, `--mode`, `--binary`, `--output-format`, `--resume`, `--check` |
| `produce` | `--config PATH`, `--check`, `--check --detailed`; concurrency and resume are configured in TOML |
| `verify` | Task path, `--level {layout,quality,full}`, `--evidence NEW_DIRECTORY` |

`produce --check` prints a compact summary; add `--detailed` for per-candidate JSON
records. TOML booleans must be unquoted `true`/`false`; invalid types and resource
limits fail before generation.

Run `programgen COMMAND --help` for the complete option list. Configuration checks
are described above; they are not resource or service availability checks.

<!-- section:configuration-and-budgets -->
## Configuration and budgets

<!-- section:which-file-to-use -->
### Which file to use

Choose [forward.toml](../configs/forward.toml) or [reverse.toml](../configs/reverse.toml).
Both files explain their settings in comments. Copy your chosen file to
`programgen.toml`, or pass `--config PATH`. `search`, `create` and `produce` read
`programgen.toml` by default.

For the first run, change the model endpoint, model identifier and, if needed,
authentication scheme. The comments explain the remaining options. The examples use placeholders for service details and keep credentials in environment variables.

When upgrading a saved Forward preset, move its specification settings into a
`[docs]` table. Merge them into the existing `[docs]` table if there is one. Use
a preset from the same source revision as the installed generator.

<!-- section:credentials-and-paths -->
### Credentials and paths

| Setting | Meaning |
| --- | --- |
| `[agent].api_base_url` | Messages-compatible endpoint; can instead come from `ANTHROPIC_BASE_URL` |
| `[agent].model` | Exact service model identifier; Claude-prefixed names select the SDK runner |
| `ANTHROPIC_API_KEY` | Model credential; `[agent].auth_token_env` can select another environment variable |
| `[agent].auth_scheme` | Default `x-api-key`; set `bearer` for an appropriate gateway |
| `GITHUB_TOKEN` / `GH_TOKEN` | GitHub search credential; explicit `search --token-file PATH` or `[search].token_file` takes precedence |
| `[create].mode` | Mode for a single task; CLI `--mode` overrides it |
| `[produce].modes` | Modes selected from an input list; the examples select one mode each |
| `[produce].candidates` | Batch input path, relative to the configuration file |
| `[produce].output` | Batch output root, relative to the configuration file |

For GitHub search, prefer the environment variables. If using a token file, store it outside the checkout (for example, `~/.config/programgen/github-token.txt`).

Search and produce paths are relative to their configuration file. Single-create
paths are relative to the current working directory. Use the task path printed by the command. Token files must exist when explicitly configured.

<!-- section:concurrency-and-execution-limits -->
### Concurrency and execution limits

These are the defaults of the **public example configurations**, including settings
inherited from the loader. Defaults used directly by internal Python classes may differ.

<!-- generated:budgets -->
| Setting | Example/default | Purpose |
| --- | --- | --- |
| `[produce].workers` | 2 | Concurrent tasks on this machine |
| `[runtime].cpu_limit` / `memory_limit` | `"4"` / `"8Gi"` | Limits for containers using runtime resource options |
| `[agent].timeout_seconds` / `max_turns` | 5,400 / 80 | Elapsed-time limit per session (seconds) and maximum agent turns |
| `[runtime].timeout_seconds` | 3,600 | Time allowed for runtime build/execution (seconds) |
| `[create].max_repair_attempts` | 1 | Maximum task-quality repair attempts |
| `[tests].max_iters` | 4, reverse | Test-generation attempts |
| `[docs].capability_workers` | 4, forward | Parallel sessions writing feature specifications for each task |
| `[docs].max_capabilities` | 12, forward | Specification grouping budget. An LLM outline can add a section for unmatched components. |
| `[env].repair_attempts` / `repair_timeout_seconds` | 2 / 300 | Environment setup proposals / shared model-response time (seconds) |
| `[env].max_measured_tests` | 500 | Test-count budget; selection depends on the language adapter; `0` removes the limit |
| `[docs].max_document_words` | 12,000 | Specification length budget (words); required descriptions may exceed it; `0` removes the limit |
<!-- endgenerated:budgets -->


Each Forward task can run several model sessions to write different feature
descriptions, as well as calls from other stages. The task worker count therefore
does not cap the total number of simultaneous model requests. Start with
`workers = 1` and `capability_workers = 1` if resources or API capacity are limited.

There is **no enforced dollar budget or single end-to-end task deadline**. Session,
stage and retry limits bound individual operations; costs and total duration depend
on the repository and model service. Monitor billing at your provider. Override
limits in the corresponding TOML tables rather than lowering quality requirements.
Forward tasks whose required content exceeds the standard budget keep that content and receive `pool="hard"`.

For slow **SDK** gateway requests, an optional `export API_TIMEOUT_MS=900000`
sets a 15-minute per-request limit (milliseconds). `[agent].timeout_seconds` is a
separate whole-session limit (seconds); increasing it alone does not change a
300-second HTTP/gateway timeout. `PROGRAMGEN_AGENT_IDLE_TIMEOUT_SECONDS` controls
how long an SDK stream may remain silent (default up to 600 seconds). Set it to
900 as well only when your service legitimately has longer silent responses.
Gateway-side limits can still terminate requests earlier. These SDK variables do
not configure the direct Messages runner. A short API preflight cannot prove that
long generation requests will finish. If requests repeatedly time out, preserve
the failure and choose a compatible model service that can complete the requests before resuming.

Forward also checks installed Node dependencies for copies of the target package
before writing the specification. `target-dependency-copy` is a candidate rejection:
select another candidate or fix the dependency isolation and add a regression test.
The final image is also checked for source and history leaks before the task is accepted.

<!-- section:multilingual-environment-repair -->
### Multilingual environment repair

Forward starts with the language adapter's setup steps, uses error messages to
repair missing prerequisites, and can then ask an optional agent for a revised
setup plan within configured limits.
The rule-based prerequisite repair loop allows up to six rounds. The agent defaults
to two proposals sharing 300 seconds of model-response time within the runtime budget.

It can propose approved dependencies, build commands and limited environment
variables. It cannot edit source/tests/lock files, replace the test command, add
test filters or relax quality thresholds. ProgramGen rebuilds the environment and runs the tests in Docker. Missing external
services and actual source defects are reported as failures.

Supported repairs include Python installation prerequisites, Node engine and build
requirements, Go modules/cgo, Rust native dependencies, Java JDK/Maven/Gradle needs,
and C/C++ headers or shared libraries. This does not add arbitrary new languages.

Set `[env].repair_agent = false` to disable agent fallback and its recipe cache.
A setup plan is cached only after the task passes full certification. Cached plans
expire after seven days and are rebuilt and tested before reuse.

<!-- section:feature-scope-and-difficulty -->
### Feature scope and difficulty

Forward currently has no feature-selection option that turns a large repository into
an independently scoped subset task. Its test-count budget can select a subset of Python tests; some
language adapters execute the whole suite. `[docs].max_capabilities` controls the
specification groups and preserves the requirements for remaining components.
An LLM outline can add a section for unmatched components.
`max_document_words` shortens the wording while keeping all required descriptions.
Tasks that exceed the standard budget can keep their full requirements with a
`hard` label. This indicates size; it is not a difficulty rating measured by agent success rates.

Start with a smaller, well-tested repository when you need a manageable first task.
Reducing a test or document budget does not guarantee an easier implementation.


<!-- section:outputs-and-recovery -->
## Outputs and recovery

<!-- section:find-a-successful-result -->
### Find a successful result

Both `create` and `produce` use the output layout below. They first certify a task
in a temporary directory, then replace any existing output only after success. `create` prints the task
directory and certification status; full evidence is stored with the task. A batch
prints progress to stderr and a JSON summary to stdout:

```text
tasks/
  promoted.jsonl                tasks that passed full certification
  failed.jsonl                  rejected candidates and execution errors
  reverse/IDENTITY/
    .publication.json          file hashes and certification record
    harbor/programgen/TASK/    reverse Harbor output
    native/                    native output, when requested
  forward/IDENTITY/
    .publication.json          file hashes and certification record
    harbor/TASK/               forward Harbor output
.programgen/produce/            saved state and logs for each candidate
```

When requested, ProgramBench native output is saved under the task's `native/` directory. Use the
paths in `promoted.jsonl`; its rows describe successful outputs. A directory or
finished process alone does not establish successful certification.

The batch summary includes `promoted`, `skipped`, `failed`, `rejected` and `errors`.
A batch can exit with code zero even when some candidates fail the build or quality
checks. Execution errors cause a nonzero exit code.
Check that you actually obtained promoted tasks.

Scripts that read Forward generation artifacts should use `forward/` within the
saved task state and `forward_instances/` for instance records. To reconstruct
historical evidence through the Python API, pass `forward_state_dir` when the
original Forward state is stored under a different directory name.

<!-- section:resume-after-interruption -->
### Resume after interruption

Repeat the same `programgen produce` command; resume is enabled in both examples.
Before skipping a completed task, it checks the input, effective configuration,
generator implementation, task-file hashes and certificate. Identical inputs share
a task identity and are processed once.

Missing or damaged output is reconstructed from retained state and verified again.
Changing the input, mode, executable or effective configuration starts a separate
set of saved work.
Failed work remains available for diagnosis. Single-task generation resumes with
`create --resume` and the same repository, commit and configuration.

Workers using the same output directory coordinate through per-task locks and a
shared limit on simultaneous local tasks.
You can change `workers` between idle runs, including moving from `create` to
`produce`; simultaneous runs must use the same limit.
New results are certified in a temporary directory and moved into place atomically;
an interruption leaves the previous complete result available. Resume also repairs a missing `promoted.jsonl` record from
a verified publication record, without regenerating the task. Ctrl+C stops new
dispatches and terminates this invocation’s workers and owned containers.
This is local resume, not distributed shard coordination.

<!-- section:quality-and-verification -->
### Quality and verification

A positive control is the reference implementation. Negative controls are known
inadequate submissions, such as an empty implementation. Scoring both checks that
the grader accepts the reference and detects those incorrect answers.
In the table, gold and rerun are the two reference runs; dummy is a simple incorrect submission.

<!-- generated:quality-table -->
| Requirement | `reverse` | `forward` |
| --- | --- | --- |
| Minimum tests | 200 validated tests used for scoring; 8 behavior categories | 20 tests run on the repository; pass rate at least 90% |
| Additional checks | Repeat reference runs, check assertions and test 8 simple incorrect programs | Python test coverage at least 50%; all required APIs described; specification at least 600 words |
| Full certification | Gold and rerun score 1; dummy scores below 1; copied reference is rejected | Offline gold and rerun finish all expected tests and score at least 0.90; empty implementation scores below 0.90 |
<!-- endgenerated:quality-table -->

<!-- section:reverse-gates -->
#### Reverse gates
<!-- generated:reverse-gates -->
- At least **200 validated tests used for scoring**, covering **8 behavior categories**.
- Each generated test must pass on the reference and its repeat run, reject
  8 fixed simple programs used as incorrect answers, and pass assertion and test-runner checks.
- When the task's own grader runs in isolation, the reference must score **1** on
  both runs using the full expected test count. Dummy must score below 1; the
  grader must reject an unchanged copy of the reference program.
- The reference must be a supported native ELF executable. Harbor checks that the
  reference service is isolated and matches direct execution across the full test
  suite. ProgramBench native output also checks isolation in its own image.
  Interpreted entrypoints cannot be promoted.

`[tests].semantic_review = true` adds model-assisted review of test meaning, with
extra model calls and acceptance checks. It is **off by default**. Test counts and
category labels alone cannot establish that every relevant behavior is covered.
<!-- endgenerated:reverse-gates -->
<!-- section:forward-gates -->
#### Forward gates
<!-- generated:forward-gates -->
- Run at least **20 repository tests**, with a pass rate of at least **90%** on the original implementation.
- Python test coverage must be at least **50%**; this metric does not apply to all languages.
- The specification must describe the required APIs used directly by tests and the
  core components they exercise indirectly, including import paths and function
  signatures. Required sections and source-leak checks must pass; the specification
  must contain at least **600 words**.
- In the final offline environment, both reference runs must finish all expected
  tests and score at least **0.90**. An empty implementation must score **below 0.90**.
- Isolation checks look for hidden files, Git objects and installed copies of the
  original implementation. Scores and metrics are recalculated from raw test output.

The empty-implementation check uses the overall task score. Individual tests may
still pass, and the empty implementation need not score zero. The scoring denominator
is the larger of the expected test count recorded during generation and the observed
passed + failed + errors count, so incomplete runs cannot shrink it.
<!-- endgenerated:forward-gates -->

Full verification also audits the final agent image for readable target implementations,
before mounting hidden tests or the golden solution. It uses the task's declared user,
package/vendor metadata and private source fingerprints retained during generation.
Confirmed copies reject publication, including copies in another virtual environment
or a readable package archive. Unrelated dependencies and public skeleton files remain
available; the audit never removes packages or changes the toolchain.

The audit has a 120-second scan budget and bounded file/archive reads. Ambiguous ownership,
isolated code matches, inaccessible files, unparsed metadata and exhausted limits
are diagnostics, not rejection reasons. `target-source-audit.log` and the consumer
`result.json` record findings, runtime paths and scan coverage. Historical tasks without
source inventories report incomplete coverage. Environment-error excerpts from gold
and rerun are also diagnostic: the existing score thresholds and completeness checks
still decide acceptance. This covers the generated task image; software subsequently
added by an inference scaffold is outside that image's certificate.

<!-- section:repeat-verification -->
#### Repeat verification

```bash
programgen verify /path/to/task
programgen verify /path/to/task --level quality
programgen verify /path/to/task --level layout
```

The default `full` level checks the task layout and verification records, then runs
the grader in an isolated Docker environment. Only this level can certify a task.
`layout` and `quality` run limited checks for diagnosis.
Verification may need online access to build or fetch images; the grader runs offline.

`create` and `produce` enforce the quality policy and require full certification.
Settings below the minimum requirements are rejected with an error. Optional model
review adds checks alongside the required execution and evidence checks.

<!-- section:use-and-extend-tasks -->
## Use tasks and extend task modes

<!-- section:agentic-training-handoff -->
### Collect trajectories with Harbor

<!-- generated:harbor-runtime -->
New tasks from both modes include their runtime configuration and can run directly in Harbor to collect agent trajectories and rewards for agentic training.

Example with Docker and Compose, Terminus-2 and an Anthropic model: after installing Harbor and configuring model credentials, run `harbor run -p /path/to/task -a terminus-2 -m anthropic/your-model`. Adjust the task path, agent and model to your setup.

For a custom model gateway, add `--ak api_base=https://your-api.example` to this Terminus-2 example. `--ak` passes an option to the agent; `api_base` specifies the model API base URL, directing requests to your gateway. Replace the URL with your service's address, or omit this option when using the provider's default endpoint. Connection options may differ for other agents.
<!-- endgenerated:harbor-runtime -->

New tasks use `programgen.harbor-runtime.v2` and Harbor's native phase network policies:
trusted scaffold setup can access the network; agent and verifier phases use `no-network`
(Harbor separately allows the model endpoint for in-container inference).
For Reverse, Harbor's trusted controller can install tools and change directory ownership as root;
the model still runs as `agent` with `no-new-privileges`, bounded capabilities and a separate oracle.
Forward retains its existing image user and dependency contract, drops `NET_RAW`/`NET_ADMIN`, and
sets `no-new-privileges` to prevent a root agent from bypassing the egress proxy with socket marks.
Legacy v1 tasks retain their exact
original isolation validation; this update does not rewrite or recertify published tasks automatically.

For slow HTTP model endpoints on Harbor 0.25, see the [proxy timeout deployment fix](#troubleshooting).

<!-- generated:lego-rl-training -->
[<img src="assets/legorl_emblem.png" alt="Lego-RL" width="32">](https://github.com/LegoX/Lego-RL) **Train with [Lego-RL](https://github.com/LegoX/Lego-RL).** ProgramGen builds and certifies tasks; Lego-RL executes them through Harbor and trains agents online in their native harnesses using the task verifier's rewards. Add the generated tasks to a [training index](https://lego-rl.pages.dev/docs/data/task-index), then configure the harness, model and compute resources using the [training guide](https://lego-rl.pages.dev/docs/training-run/training).
<!-- endgenerated:lego-rl-training -->

<!-- section:shared-pipeline-design -->
### How the pipeline supports extension

`ModeHandler` defines mode-specific building, generation, quality evaluation and
output. `CandidateFlow` and `RepairCoordinator` orchestrate stages and feedback-driven
repairs; `production.py` handles concurrency, certification and resume after checking saved results.
Reverse's behavioral-test generation and Forward's specification generation
already run through these interfaces.

<!-- generated:extension-summary -->
The shared pipeline provides a starting point for **cross-language reconstruction, feature development, performance optimization and stateful service reconstruction**. Each needs its own task logic and verification rules. These are proposed extensions; the available modes are `reverse` and `forward`.
<!-- endgenerated:extension-summary -->

<!-- section:extension-directions -->
### Task directions to build on

<!-- generated:extension-directions -->
| Task direction | What you can reuse | What you need to add |
| --- | --- | --- |
| **Cross-language reconstruction** — implement selected library APIs in another language | Reverse reference execution and behavior tests; Forward API analysis and specification writing | Test drivers for both languages, equivalent behavior, a working target-language reference, and checks that prevent calling the original library |
| **Feature development** — add or restore functionality in an existing repository | Forward environment setup and repository tests; shared repair and publication steps | Remove only the chosen functionality or build a reference for the new feature; check the requested behavior, existing features and compatibility |
| **Performance optimization** — improve speed or memory use while preserving behavior | Reference correctness checks, repeated runs and isolated verification | A proven achievable target, hidden workloads and reliable measurements; require correctness before awarding performance rewards |
| **Stateful service reconstruction** — reproduce an API and how requests change its state | Reference-service isolation, task packaging and certification workflow | HTTP/session drivers; service startup, reset, persistence and concurrency checks. Start with the API, then add UI checks if needed. |
<!-- endgenerated:extension-directions -->

**Define exactly what the agent should implement.** Choose the APIs or features, their required dependencies, the starting project,
feedback available to the agent and the hidden tests. This
can support a curriculum from one capability to cross-module integration across
modes. Feature selection is not yet implemented; test-count and document-length
budgets do not provide it. See [feature scope and difficulty](#feature-scope-and-difficulty).

Start with cross-language reconstruction or feature development, then progress to
performance and service tasks. Each direction needs its own quality rules and grader checks. It can reuse
concurrent generation, saved-state recovery and publication. New languages
can use language adapters; service protocols can begin as drivers. Create a new mode when the task needs a different generation and verification workflow.

<!-- section:where-to-extend-the-project -->
### Core source layout

Files live directly in `src/`; the installed Python package is named `programgen`.
Read `pipeline.py` first, then `modes/base.py` and either existing mode's `mode.py`.

| Path under `src/` | Responsibility |
| --- | --- |
| `cli.py`, `config.py`, `models.py` | Commands, validated configuration and shared data structures |
| `inventory/` | Repository search, fixed revisions and input profiling |
| `pipeline.py`, `production.py` | Shared stages and repair attempts; concurrent generation, certification and saving accepted tasks |
| `modes/base.py`, `modes/registry.py` | Mode contract, registration and per-mode build configuration |
| `modes/reverse/`, `modes/forward/` | Each mode's reference, tests, specification, environment and output logic |
| `agent/`, `resources/prompts/` | Model sessions, tools, retries and task-generation prompts |
| `execution/` | Container execution, runtime selection, sandboxing and stage state |
| `artifacts/` | Task formats, result records and the reference service |
| `verification/` | Quality floors, generation evidence, isolation checks and verification with the task's own grader |

<!-- section:adding-a-mode -->
### Add a mode for another long-horizon coding task

This is a **source-level extension**. The public CLI, configuration and certifier
currently support `reverse` and `forward`; registration alone does not make a new
mode usable through `create` and `produce`.

1. **Define the task and its rules.** Specify what the agent must build, what it can see,
   the starting environment, hidden tests and reference answer. For example, a
   constrained feature-reconstruction task needs an explicit feature boundary and
   tests that measure it. Set measurable acceptance rules and negative controls.
2. **Implement the mode.** Add a module under `modes/` implementing `ModeHandler`:
   `check_buildability`, `promote`, `evaluate_quality` and `publish`. Override
   `static_check` when needed. Existing modes use `TaskMode`, an adapter exposing
   reference, test, specification, environment and output hooks. Return repairable
   or terminal quality decisions so the shared repair loop can respond correctly.
3. **Connect configuration and inputs.** Register the handler in `modes/registry.py`,
   with a build-config factory if needed. Extend the allowed modes in `modes/__init__.py`,
   CLI/configuration and candidate validation; add a commented preset. Check
   `production.py`'s per-mode configuration and output validation. New subpackages
   also need entries in `pyproject.toml`'s explicit package list.
4. **Integrate certification.** Add the output layout and generation-evidence
   mapping, including the mode-specific handling in `CandidateFlow.publish`.
   Extend `verification/` to recognize the task, enforce its quality rules and
   run its grader in isolation. Preserve task-file hashes, publication records
   and validation on resume. A handler's `publish` result alone is not a production
   certificate.
5. **Verify the complete path.** Test invalid inputs and requirement failures, repairs, isolation,
   reference/negative controls and stale-state rejection. From an installed
   package, generate a fresh task through `create` and a batch through `produce`;
   require full certification and a `promoted.jsonl` record. Repeat the batch to
   check resume, and run existing Reverse/Forward regressions.

A new language within an existing task direction usually belongs in that mode's
profiling, build/test measurement and runtime adapters; it does not require a new
mode. See [CONTRIBUTING.md](../CONTRIBUTING.md) for development and acceptance checks.

<!-- section:troubleshooting -->
## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Cannot clone ProgramGen | GitHub repository access and your Git authentication |
| Docker startup preflight fails | Daemon availability and your user's Docker access; build the configured toolchain image for reverse |
| Missing `tmux` or `asciinema` | Rebuild the Reverse toolchain with the current Dockerfile. Forward installs these tools when building its offline inference image; regenerate older tasks with the current version. |
| Model request fails | Messages protocol/tool support, exact model name, endpoint, credential variable and auth scheme |
| `--check` passes but generation fails | Configuration checks do not exercise Docker, network or the model service |
| Unsupported runtime/build system | Supported-language table and repository version declarations; do not silently replace pinned dependencies |
| Build rejection | Candidate's build log, executable target and missing prerequisites; choose a compatible input if needed |
| Quality rejection | Retained quality report; repair must satisfy the same gates |
| Full verification fails | Raw grader logs, metrics and isolation checks under the reported evidence path |
| API overload or memory pressure | Reduce `workers` and forward `capability_workers`; adjust runtime resource limits |
| No promoted tasks | Read the summary and `failed.jsonl`; normal rejection is not successful task generation |
| Interrupted batch | Restore the service/resources, then rerun the same command with resume enabled |

Keep the reported work directory when filing an issue. Include the mode, fixed
commit, command, configuration with credentials removed, and relevant logs.

**HTTP model endpoints with Harbor 0.25.** Its Docker egress proxy defaults to a
15-second HTTP response-header timeout, which can interrupt slow model calls.
A controlled delayed-response test verifies that setting GOST's `readTimeout`
to `1h` fixes this without changing the allowlist or isolation rules. From this
repository root, using the Python environment in which Harbor is installed:

```bash
PROGRAMGEN_HARBOR_SITE_PACKAGES=$(python -c 'import pathlib, harbor; print(pathlib.Path(harbor.__file__).parent.parent)')
patch --forward -p0 -d "$PROGRAMGEN_HARBOR_SITE_PACKAGES" < tools/harbor-http-timeout.patch
```

This is a Harbor deployment configuration fix; tasks do not modify the consumer's
installation. Harbor rebuilds its proxy image from the changed configuration on
the next run. Client and trial timeouts still apply. The patch targets the tested
Harbor 0.25 configuration: if it does not match, inspect the version and existing
configuration instead of forcing it. Replace `--forward` with `-R` to revert,
and recheck the configuration after upgrading Harbor.

<!-- section:glossary -->
### Glossary

| Term | Meaning |
| --- | --- |
| Candidate | Repository + fixed commit, before task construction and acceptance |
| Reference / golden | The original executable or implementation used to check the task |
| Oracle | Reverse's queryable reference service; also used generally for a reference solution |
| Gold / rerun | Two runs of the reference implementation used to check its score and repeatability |
| Dummy / empty implementation | A deliberately inadequate submission used as a negative control |
| Closed-book | The solving environment does not expose the target implementation or hidden verifier materials |
| Promote / publish | Accept a task and write a certified result to the local output; this does not upload it to a hosting service |
| Hard pool | A Forward task kept with all its requirements despite exceeding the standard budget, labeled `pool="hard"` |
| Certificate / receipt | Records from full task verification / the publication record linking files to their verification results |

ProgramGen code uses [Apache-2.0](../LICENSE); source repositories and third-party task materials keep their applicable licenses.

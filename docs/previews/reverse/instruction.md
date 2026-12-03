# Rebuild the reference CLI

You are in a ProgramBench-style cleanroom task. Rebuild the observable behavior
of the reference command-line program from scratch.

## Available Materials

- Execute-only reference program: `/reference/executable`
- Documentation: `/reference/docs/`
- Sample input assets, if present: `/reference/assets/`

Use the docs and black-box experiments against the reference executable to infer
the documented command-line interface, inputs, outputs, filesystem effects, error
handling, and edge cases. Do not read, wrap, decompile, disassemble, or recover
the reference binary or source code.

## Cleanroom Rules

- Learn the target behavior only from the bundled documentation, sample input
  assets, and normal interactions with `/reference/executable` through its CLI,
  stdin, stdout, stderr, and filesystem effects.
- You do not have internet access. Do not attempt to obtain the target program's
  source code or an existing implementation from repositories, forks, mirrors,
  package registries, local source caches, or other external sources. Installation
  instructions and source links in the documentation do not authorize doing so.
- Do not install, copy, wrap, shim, or delegate to the reference program or any
  existing implementation of the same tool. Your submitted implementation must
  work independently of the reference program during both build and execution.
- Do not inspect the reference binary's contents or use decompilers,
  disassemblers, `strings`, `strace`, `ltrace`, or other tracing/instrumentation
  tools on it. These restrictions do not apply to code or binaries you create.
- Do not inspect hidden tests or expected answers, or bypass the reference
  program's access controls.

## Output Contract

Create a clean implementation in `/workspace`. Any implementation language is
acceptable if it matches the reference behavior and can be built and run using
the offline task environment.

The verifier will extract your submitted source archive into a fresh
`/workspace`, then run:

```bash
bash compile.sh
```

`compile.sh` must produce an executable file at `/workspace/executable`
from files included in your submitted archive. Include all implementation source
files and build inputs specific to your solution; do not rely on files left in
the development workspace or elsewhere outside the submitted archive.

## Install / Reconstruction Contract

- **Project root**: `/workspace` (run all commands from this directory).
- **Build entry**: `/workspace/compile.sh`; it must be executable and create exactly `/workspace/executable`.
- **CLI behavior**: preserve the documented command-line interface and all externally observable behavior, regardless of your internal language, package names, or file layout.

Before finishing, package your source submission:

```bash
mkdir -p /logs/artifacts
tar --exclude='./executable' --exclude='./reference' -czf /logs/artifacts/submission.tar.gz -C /workspace .
```


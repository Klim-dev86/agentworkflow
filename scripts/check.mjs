import { spawnSync } from 'node:child_process'
import {
  closeSync,
  fstatSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  openSync,
  readSync,
  rmSync,
} from 'node:fs'
import { join, resolve } from 'node:path'
import { stripVTControlCharacters } from 'node:util'

const jsonMode = process.argv.includes('--json')
const stageNames = ['typecheck', 'lint', 'format:check', 'test']
const started = performance.now()

const report = {
  schemaVersion: 1,
  status: 'passed',
  durationMs: 0,
  failedStage: null,
  stages: [],
}

function compactDiagnostic(value) {
  const clean = stripVTControlCharacters(value).trim()

  if (clean.length <= 4000) {
    return { diagnostic: clean, truncated: false }
  }

  return {
    diagnostic: clean.slice(0, 1980) + '\n...[truncated]...\n' + clean.slice(-1980),
    truncated: true,
  }
}

function readAt(fd, length, position) {
  const buffer = Buffer.alloc(length)
  let offset = 0

  while (offset < length) {
    const count = readSync(fd, buffer, offset, length - offset, position + offset)

    if (count === 0) break

    offset += count
  }

  return buffer.subarray(0, offset).toString('utf8')
}

function readDiagnostic(fd) {
  const size = fstatSync(fd).size
  const limit = 8192

  if (size <= limit * 2) {
    return {
      text: readAt(fd, size, 0),
      truncated: false,
    }
  }

  return {
    text: readAt(fd, limit, 0) + '\n...[capture truncated]...\n' + readAt(fd, limit, size - limit),
    truncated: true,
  }
}

function runStage(name) {
  if (!jsonMode) {
    return spawnSync('pnpm', ['run', name], {
      stdio: ['ignore', 'inherit', 'inherit'],
    })
  }

  const root = resolve('.aw-tmp')

  mkdirSync(root, { recursive: true, mode: 0o700 })

  if (!lstatSync(root).isDirectory()) {
    throw new Error('Invalid quality gate temporary directory')
  }

  const temp = mkdtempSync(join(root, 'check-'))

  let out
  let err

  try {
    out = openSync(join(temp, 'stdout.log'), 'wx+', 0o600)
    err = openSync(join(temp, 'stderr.log'), 'wx+', 0o600)

    const result = spawnSync('pnpm', ['run', name], {
      stdio: ['ignore', out, err],
    })

    if (result.status === 0 && !result.error) {
      return result
    }

    const stdout = readDiagnostic(out)
    const stderr = readDiagnostic(err)

    return {
      ...result,
      stdout: stdout.text,
      stderr: stderr.text,
      captureTruncated: stdout.truncated || stderr.truncated,
    }
  } finally {
    try {
      if (out !== undefined) closeSync(out)
      if (err !== undefined) closeSync(err)
    } finally {
      rmSync(temp, { recursive: true, force: true })
    }
  }
}

for (const name of stageNames) {
  if (report.status !== 'passed') {
    report.stages.push({ name, status: 'skipped' })
    continue
  }

  const stageStarted = performance.now()

  let result

  try {
    result = runStage(name)
  } catch (error) {
    result = { status: null, error }
  }

  const infrastructureError = Boolean(result.error) || result.status === null

  const status = infrastructureError ? 'error' : result.status === 0 ? 'passed' : 'failed'

  const stage = {
    name,
    status,
    exitCode: result.status,
    durationMs: Math.round(performance.now() - stageStarted),
  }

  if (status !== 'passed') {
    report.status = status
    report.failedStage = name

    if (jsonMode) {
      const diagnostic = compactDiagnostic(
        [result.stdout, result.stderr, result.error?.message, result.signal]
          .filter(Boolean)
          .join('\n'),
      )

      Object.assign(stage, diagnostic, {
        truncated: diagnostic.truncated || Boolean(result.captureTruncated),
      })
    } else if (result.error) {
      console.error(result.error.message)
    }
  }

  report.stages.push(stage)
}

report.durationMs = Math.round(performance.now() - started)

if (jsonMode) {
  console.log(JSON.stringify(report))
} else {
  console.log(`Quality gate: ${report.status} (${report.durationMs}ms)`)

  if (report.failedStage) {
    console.error(`Stopped at: ${report.failedStage}`)
  }
}

process.exitCode = report.status === 'passed' ? 0 : report.status === 'failed' ? 1 : 2

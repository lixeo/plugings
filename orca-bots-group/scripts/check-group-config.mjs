#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';

export const EXPECTED_ROLES = Object.freeze([
  '01-lead',
  '02-researcher',
  '03-builder-1',
  '04-reviewer',
  '05-verifier',
  '06-repo-steward',
  '07-builder-2',
  '08-adversarial-verifier',
]);

export const REQUIRED_SOUL_HEADINGS = Object.freeze([
  '## 协作联动（上游输入 / 下游交接 / 反馈回流）',
  '## 职责与能力权限',
  '## 核心行为与反迎合铁律',
  '## 升级与终止条件',
  '## Never',
]);

export const MAX_SUMMARY_CODE_POINTS = 120;
export const MAX_PHYSICAL_LINES = 800;

const SELF_EXCLUDED_REL_PATHS = new Set([
  'scripts/check-group-config.mjs',
  'scripts/check-group-config.test.mjs',
]);

const SENSITIVE_DIR_NAMES = new Set(['.orca', 'node_modules', '__pycache__']);
const SENSITIVE_FILE_PATTERNS = [/\.sqlite[^/]*$/i, /\.log$/i];

const LEAK_RULES = Object.freeze([
  ['leak-abs-posix-home', 'POSIX home absolute path', /(?<![A-Za-z0-9_~./])\/(?:home|Users)\/[A-Za-z0-9._-]+(?![A-Za-z0-9._-])/],
  ['leak-abs-win-users', 'Windows drive user directory path', /(?<![A-Za-z0-9])[A-Za-z]:[\\/]Users[\\/]/i],
  ['leak-abs-wsl-mount', 'WSL /mnt/<drive>/ path', /(?<![A-Za-z0-9_./])\/mnt\/[a-z]\//i],
  ['leak-file-uri', 'file:/// URI', /\bfile:\/\/\//i],
  ['leak-abs-root', 'System /root/ path', /(?<![A-Za-z0-9_~./])\/root\//],
  ['leak-bot-uuid', 'Internal bot:UUID identifier', /\bbot:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/i],
  ['leak-orca-session-id', 'Internal orca_session_id: prefix', /\borca_session_id:/i],
  ['leak-bot-group-member', 'Internal bot-group-member- prefix', /\bbot-group-member-/i],
  ['leak-orca-session-env', 'ORCA_SESSION_ID marker', /\bORCA_SESSION_ID\b/],
  ['leak-github-token', 'GitHub token prefix', /(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,})/],
  ['leak-openai-key', 'OpenAI-style sk- key', /(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{8,}/],
  ['leak-aws-key', 'AWS AKIA access key', /(?<![A-Za-z0-9])AKIA[0-9A-Z]{12,}\b/],
  ['leak-pem-private-key', 'PEM private key header/footer', /-----+(?:BEGIN|END) [A-Z0-9 ]*PRIVATE KEY-----+/],
  ['leak-url-credentials', 'URL with embedded credentials', /\b[a-zA-Z][a-zA-Z0-9+.-]*:\/\/[^/\s:@"'`<>]+:[^/\s@"'`<>]+@[^/\s"'`<>]+/],
  ['leak-jwt', 'JWT token', /(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]*)?/],
  ['leak-slack-token', 'Slack token prefix', /(?<![A-Za-z0-9_-])xox[baprs]-[A-Za-z0-9-]{8,}/],
]);

const LEGACY_RULES = Object.freeze([
  [
    'legacy-reference',
    'legacy relative path to migrated context hub (use canonical GitHub URL)',
    new RegExp('(?:\\.\\.[\\\\/])+' + 'bots-context' + '-hub(?![A-Za-z0-9_-])', 'i'),
  ],
  [
    'legacy-reference',
    'legacy migrated context hub subpath or old CLI path (use canonical URL or cli-shim.mjs)',
    new RegExp('(?<!\\.\\.[\\\\/])(?<!github\\.com\\/lixeo\\/)' + 'bots-context' + '-hub[\\\\/](?:docs|skills|mcp)[\\\\/]', 'i'),
  ],
  [
    'legacy-reference',
    'legacy group context placeholder (use <shared-context-dir>)',
    new RegExp('\\bgroup-' + 'orca\\b', 'i'),
  ],
  [
    'legacy-wording',
    'legacy word-budget wording (cite bots-context-hub L1 canonical URL instead)',
    new RegExp('(?<!\\d)400' + '\\s*字'),
  ],
  [
    'legacy-wording',
    'legacy micro-format wording (cite bots-context-hub L1 canonical URL instead)',
    new RegExp('微' + '格式'),
  ],
]);

function addViolation(violations, rule, file, message, line = null) {
  violations.push({ rule, file, line, message });
}

export function formatUsage() {
  return [
    'Usage: node orca-bots-group/scripts/check-group-config.mjs [options]',
    '',
    'Options:',
    '  --root <dir>         Path to orca-bots-group directory (default: orca-bots-group)',
    '  --readme <file>      Path to root README.md (default: <parent of root>/README.md)',
    '  --no-readme          Skip root README index link check and README leak scan',
    '  --deny-file <file>   Optional newline-delimited extra literal deny list (# comments ignored)',
    '  --help, -h           Show this help message and exit 0',
  ].join('\n');
}

export function parseArgs(argv) {
  const opts = {
    root: 'orca-bots-group',
    readme: null,
    noReadme: false,
    denyFile: null,
    help: false,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') {
      opts.help = true;
      continue;
    }
    if (arg === '--no-readme') {
      opts.noReadme = true;
      continue;
    }

    const takeValue = (flag, inlineVal) => {
      if (inlineVal !== undefined) {
        if (inlineVal.length === 0) throw new Error(`Missing value for ${flag}`);
        return inlineVal;
      }
      const next = argv[i + 1];
      if (next === undefined || next.length === 0 || next.startsWith('-')) {
        throw new Error(`Missing value for ${flag}`);
      }
      i += 1;
      return next;
    };

    if (arg === '--root' || arg.startsWith('--root=')) {
      opts.root = takeValue('--root', arg.includes('=') ? arg.slice(7) : undefined);
    } else if (arg === '--readme' || arg.startsWith('--readme=')) {
      opts.readme = takeValue('--readme', arg.includes('=') ? arg.slice(9) : undefined);
    } else if (arg === '--deny-file' || arg.startsWith('--deny-file=')) {
      opts.denyFile = takeValue('--deny-file', arg.includes('=') ? arg.slice(12) : undefined);
    } else {
      throw new Error(`Unknown argument: ${arg}`);
    }
  }

  return opts;
}

export function countPhysicalLines(text) {
  if (text.length === 0) return 0;
  const normalized = text.endsWith('\n') ? text.slice(0, -1) : text;
  return normalized.split('\n').length;
}

function isBinaryBuffer(buf) {
  const sampleLen = Math.min(buf.length, 8192);
  for (let i = 0; i < sampleLen; i += 1) {
    if (buf[i] === 0) return true;
  }
  return false;
}

function stripInlineCodeSpans(line) {
  let out = '';
  let i = 0;
  while (i < line.length) {
    if (line[i] !== '`') {
      out += line[i];
      i += 1;
      continue;
    }
    let tickCount = 0;
    while (i + tickCount < line.length && line[i + tickCount] === '`') tickCount += 1;
    const fence = '`'.repeat(tickCount);
    let searchFrom = i + tickCount;
    let closeIdx = -1;
    while (searchFrom < line.length) {
      const idx = line.indexOf(fence, searchFrom);
      if (idx === -1) break;
      const beforeOk = idx === 0 || line[idx - 1] !== '`';
      const afterPos = idx + tickCount;
      const afterOk = afterPos >= line.length || line[afterPos] !== '`';
      if (beforeOk && afterOk) {
        closeIdx = idx;
        break;
      }
      searchFrom = idx + 1;
    }
    if (closeIdx !== -1) {
      out += ' '.repeat(closeIdx + tickCount - i);
      i = closeIdx + tickCount;
    } else {
      out += fence;
      i += tickCount;
    }
  }
  return out;
}

function iterateNonFencedLines(markdown, visitor) {
  const lines = markdown.replace(/^\uFEFF/, '').split(/\r?\n/);
  let fenceChar = null;
  let fenceLen = 0;

  for (let idx = 0; idx < lines.length; idx += 1) {
    const line = lines[idx];
    if (fenceChar === null) {
      const openMatch = /^\s*(`{3,})[^`]*$/.exec(line) ?? /^\s*(~{3,})/.exec(line);
      if (openMatch) {
        fenceChar = openMatch[1][0];
        fenceLen = openMatch[1].length;
        continue;
      }
      visitor(line, idx + 1);
    } else if (new RegExp(`^\\s*${fenceChar}{${fenceLen},}\\s*$`).test(line)) {
      fenceChar = null;
      fenceLen = 0;
    }
  }
}

export function extractFirstParagraph(markdown) {
  const lines = markdown.replace(/^\uFEFF/, '').split(/\r?\n/);
  let i = 0;
  while (i < lines.length && lines[i].trim() === '') i += 1;
  if (i >= lines.length || !/^#\s+\S/.test(lines[i])) return null;

  i += 1;
  while (i < lines.length && lines[i].trim() === '') i += 1;
  if (i >= lines.length) return null;

  const isBlockDelimiter = (s) =>
    /^#{1,6}\s/.test(s) || /^(?:```|~~~)/.test(s) || /^[-*_]{3,}\s*$/.test(s);

  const firstTrimmed = lines[i].trim();
  if (isBlockDelimiter(firstTrimmed) || firstTrimmed.startsWith('>')) return null;

  const paraLines = [];
  while (i < lines.length) {
    const trimmed = lines[i].trim();
    if (trimmed === '' || isBlockDelimiter(trimmed)) break;
    paraLines.push(trimmed);
    i += 1;
  }

  const joined = paraLines.join(' ').trim();
  return joined.length > 0 ? joined : null;
}

export function extractMarkdownLinks(markdown) {
  const links = [];
  const linkRe = /!?\[[^\]\r\n]*\]\(([^)\r\n]+)\)/g;

  iterateNonFencedLines(markdown, (line, lineNo) => {
    const cleanLine = stripInlineCodeSpans(line);
    linkRe.lastIndex = 0;
    let match;
    while ((match = linkRe.exec(cleanLine)) !== null) {
      let raw = match[1].trim();
      if (raw.startsWith('<')) {
        const endAngle = raw.indexOf('>');
        if (endAngle > 1) raw = raw.slice(1, endAngle).trim();
      } else {
        raw = raw.split(/\s+/)[0];
      }
      if (raw.length > 0) links.push({ target: raw, line: lineNo });
    }
  });

  return links;
}

function resolveRepoLinkTarget(mdFilePath, rawTarget, repoRoot) {
  if (rawTarget.startsWith('#')) {
    return { status: 'external' };
  }
  const withoutFrag = rawTarget.split('#')[0].split('?')[0];
  if (withoutFrag.length === 0) return { status: 'external' };
  let decoded = withoutFrag;
  try {
    decoded = decodeURIComponent(withoutFrag);
  } catch {
    decoded = withoutFrag;
  }
  if (
    withoutFrag.startsWith('/') ||
    withoutFrag.startsWith('\\') ||
    decoded.startsWith('/') ||
    decoded.startsWith('\\') ||
    /^[a-zA-Z]:/.test(withoutFrag) ||
    /^[a-zA-Z]:/.test(decoded) ||
    /^file:/i.test(withoutFrag) ||
    /^file:/i.test(decoded)
  ) {
    return { status: 'outside-repo', reason: 'absolute filesystem path or file URI' };
  }
  if (/^[a-zA-Z][a-zA-Z0-9+.-]+:/.test(withoutFrag)) {
    return { status: 'external' };
  }
  const resolved = path.resolve(path.dirname(mdFilePath), decoded);
  const rel = path.relative(repoRoot, resolved);
  if (rel === '..' || rel.startsWith(`..${path.sep}`) || rel.startsWith('../') || path.isAbsolute(rel)) {
    return { status: 'outside-repo', reason: 'escapes repository root', resolved };
  }
  return { status: 'ok', resolved };
}

function loadDenyTerms(denyFilePath) {
  const content = fs.readFileSync(denyFilePath, 'utf8');
  return content
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !line.startsWith('#'));
}

function scanBuiltinLeaks(filePath, text, violations) {
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const lineText = lines[i];
    const lineNo = i + 1;
    for (const [rule, label, regex] of LEAK_RULES) {
      if (regex.test(lineText)) {
        addViolation(violations, rule, filePath, `Disallowed ${label} detected`, lineNo);
      }
    }
  }
}

function scanLegacyRegressions(filePath, text, violations) {
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const lineText = lines[i];
    const lineNo = i + 1;
    for (const [rule, label, regex] of LEGACY_RULES) {
      if (regex.test(lineText)) {
        addViolation(violations, rule, filePath, `Disallowed ${label} detected`, lineNo);
      }
    }
  }
}

function scanDenyTerms(filePath, text, denyTerms, violations) {
  if (denyTerms.length === 0) return;
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const lineText = lines[i];
    const lineNo = i + 1;
    for (const term of denyTerms) {
      if (lineText.includes(term)) {
        addViolation(violations, 'leak-deny-term', filePath, `Matched deny-file term: ${term}`, lineNo);
      }
    }
  }
}

function checkRolesDirectory(rootDir, violations) {
  const rolesDir = path.join(rootDir, 'roles');
  if (!fs.existsSync(rolesDir)) {
    addViolation(violations, 'roles-dir-missing', rolesDir, 'Missing roles/ directory');
    return;
  }
  const rolesStat = fs.lstatSync(rolesDir);
  if (!rolesStat.isDirectory() || rolesStat.isSymbolicLink()) {
    addViolation(violations, 'roles-dir-invalid', rolesDir, 'roles/ must be a regular directory');
    return;
  }

  const expectedSet = new Set(EXPECTED_ROLES);
  const actualEntries = fs.readdirSync(rolesDir);
  const actualSet = new Set(actualEntries);

  for (const entry of actualEntries) {
    const entryPath = path.join(rolesDir, entry);
    if (!expectedSet.has(entry)) {
      addViolation(violations, 'roles-unexpected-entry', entryPath, `Unexpected entry in roles/: ${entry}`);
      continue;
    }
    const st = fs.lstatSync(entryPath);
    if (!st.isDirectory() || st.isSymbolicLink()) {
      addViolation(violations, 'roles-entry-not-dir', entryPath, `Role entry must be a regular directory: ${entry}`);
    }
  }

  for (const roleName of EXPECTED_ROLES) {
    const roleDir = path.join(rolesDir, roleName);
    if (!actualSet.has(roleName)) {
      addViolation(violations, 'roles-missing', roleDir, `Missing required role directory: ${roleName}`);
      continue;
    }
    const roleStat = fs.lstatSync(roleDir);
    if (!roleStat.isDirectory() || roleStat.isSymbolicLink()) continue;

    const soulPath = path.join(roleDir, 'SOUL.md');
    if (!fs.existsSync(soulPath) || !fs.lstatSync(soulPath).isFile()) {
      addViolation(violations, 'soul-missing', soulPath, `Missing SOUL.md in role ${roleName}`);
      continue;
    }

    const soulText = fs.readFileSync(soulPath, 'utf8');
    const summary = extractFirstParagraph(soulText);
    if (!summary) {
      addViolation(
        violations,
        'soul-summary-missing',
        soulPath,
        `Missing non-heading first summary paragraph after title in ${roleName}/SOUL.md`,
      );
    } else {
      const codePoints = Array.from(summary).length;
      if (codePoints > MAX_SUMMARY_CODE_POINTS) {
        addViolation(
          violations,
          'soul-summary-too-long',
          soulPath,
          `First summary paragraph in ${roleName}/SOUL.md has ${codePoints} Unicode code points (max ${MAX_SUMMARY_CODE_POINTS})`,
        );
      }
    }

    const headings = new Set();
    iterateNonFencedLines(soulText, (line) => {
      const trimmed = line.trim();
      if (trimmed.startsWith('## ')) headings.add(trimmed);
    });
    for (const requiredHeading of REQUIRED_SOUL_HEADINGS) {
      if (!headings.has(requiredHeading)) {
        addViolation(
          violations,
          'soul-section-missing',
          soulPath,
          `Missing required section heading "${requiredHeading}" in ${roleName}/SOUL.md`,
        );
      }
    }
  }
}

function walkManagedTree(rootDir, repoRoot, currentDir, denyTerms, checkedFiles, violations) {
  for (const name of fs.readdirSync(currentDir).sort()) {
    const fullPath = path.join(currentDir, name);
    const st = fs.lstatSync(fullPath);
    if (st.isSymbolicLink()) continue;

    if (st.isDirectory()) {
      if (SENSITIVE_DIR_NAMES.has(name)) {
        addViolation(violations, 'runtime-artifact-dir', fullPath, `Disallowed runtime directory: ${name}`);
        continue;
      }
      walkManagedTree(rootDir, repoRoot, fullPath, denyTerms, checkedFiles, violations);
      continue;
    }

    if (!st.isFile()) continue;

    if (SENSITIVE_FILE_PATTERNS.some((re) => re.test(name))) {
      addViolation(violations, 'runtime-artifact-file', fullPath, `Disallowed runtime file: ${name}`);
      continue;
    }

    const buf = fs.readFileSync(fullPath);
    if (isBinaryBuffer(buf)) continue;

    const text = buf.toString('utf8');
    checkedFiles.push(fullPath);

    const lineCount = countPhysicalLines(text);
    if (lineCount > MAX_PHYSICAL_LINES) {
      addViolation(
        violations,
        'line-limit',
        fullPath,
        `File has ${lineCount} physical lines (max ${MAX_PHYSICAL_LINES})`,
      );
    }

    if (name.endsWith('.md')) {
      for (const link of extractMarkdownLinks(text)) {
        const linkCheck = resolveRepoLinkTarget(fullPath, link.target, repoRoot);
        if (linkCheck.status === 'external') continue;
        if (linkCheck.status === 'outside-repo') {
          addViolation(
            violations,
            'link-outside-repo',
            fullPath,
            `Markdown link outside repository boundary: ${link.target}`,
            link.line,
          );
          continue;
        }
        if (!fs.existsSync(linkCheck.resolved)) {
          addViolation(violations, 'broken-link', fullPath, `Broken relative Markdown link: ${link.target}`, link.line);
        }
      }
    }

    const relPosix = path.relative(rootDir, fullPath).split(path.sep).join('/');
    if (!SELF_EXCLUDED_REL_PATHS.has(relPosix)) {
      scanBuiltinLeaks(fullPath, text, violations);
      scanLegacyRegressions(fullPath, text, violations);
    }
    scanDenyTerms(fullPath, text, denyTerms, violations);
  }
}

function checkRootReadme(rootDir, repoRoot, readmePath, denyTerms, checkedFiles, violations) {
  if (!fs.existsSync(readmePath) || !fs.lstatSync(readmePath).isFile()) {
    addViolation(violations, 'readme-missing', readmePath, `Root README not found: ${readmePath}`);
    return;
  }

  const buf = fs.readFileSync(readmePath);
  if (isBinaryBuffer(buf)) {
    addViolation(violations, 'readme-binary', readmePath, 'Root README appears to be binary');
    return;
  }

  const text = buf.toString('utf8');
  checkedFiles.push(readmePath);

  const rootPrefix = rootDir + path.sep;
  let hasValidIndexLink = false;
  for (const link of extractMarkdownLinks(text)) {
    const linkCheck = resolveRepoLinkTarget(readmePath, link.target, repoRoot);
    if (linkCheck.status === 'external') continue;
    if (linkCheck.status === 'outside-repo') {
      addViolation(
        violations,
        'link-outside-repo',
        readmePath,
        `Root README Markdown link outside repository boundary: ${link.target}`,
        link.line,
      );
      continue;
    }
    const { resolved } = linkCheck;
    if (!fs.existsSync(resolved)) {
      addViolation(
        violations,
        'broken-link',
        readmePath,
        `Broken relative Markdown link in root README: ${link.target}`,
        link.line,
      );
      continue;
    }
    if (resolved === rootDir || resolved.startsWith(rootPrefix)) {
      hasValidIndexLink = true;
    }
  }

  if (!hasValidIndexLink) {
    addViolation(
      violations,
      'readme-index-missing',
      readmePath,
      `Root README must contain a valid relative link into ${path.basename(rootDir)}/`,
    );
  }

  scanBuiltinLeaks(readmePath, text, violations);
  scanLegacyRegressions(readmePath, text, violations);
  scanDenyTerms(readmePath, text, denyTerms, violations);
}

export function checkGroupConfig(options = {}) {
  const rootDir = path.resolve(options.root ?? 'orca-bots-group');
  const repoRoot = path.dirname(rootDir);
  const noReadme = Boolean(options.noReadme);
  const readmePath = noReadme
    ? null
    : path.resolve(options.readme ?? path.join(repoRoot, 'README.md'));
  const denyTerms = options.denyFile ? loadDenyTerms(path.resolve(options.denyFile)) : [];

  const violations = [];
  const checkedFiles = [];

  if (!fs.existsSync(rootDir) || !fs.lstatSync(rootDir).isDirectory()) {
    addViolation(violations, 'root-missing', rootDir, `Group config root directory not found: ${rootDir}`);
    return { ok: false, rootDir, readmePath, checkedFiles, violations };
  }

  checkRolesDirectory(rootDir, violations);
  walkManagedTree(rootDir, repoRoot, rootDir, denyTerms, checkedFiles, violations);

  if (!noReadme && readmePath) {
    checkRootReadme(rootDir, repoRoot, readmePath, denyTerms, checkedFiles, violations);
  }

  return { ok: violations.length === 0, rootDir, readmePath, checkedFiles, violations };
}

function runCli() {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    process.stderr.write(`Error: ${err.message}\n\n${formatUsage()}\n`);
    process.exit(2);
  }

  if (opts.help) {
    process.stdout.write(`${formatUsage()}\n`);
    process.exit(0);
  }

  let result;
  try {
    result = checkGroupConfig(opts);
  } catch (err) {
    process.stderr.write(`Error: ${err.message}\n`);
    process.exit(2);
  }

  if (!result.ok) {
    process.stderr.write(`Found ${result.violations.length} violation(s):\n`);
    for (const v of result.violations) {
      const loc = v.line !== null ? `${v.file}:${v.line}` : v.file;
      process.stderr.write(`  - [${v.rule}] ${loc}: ${v.message}\n`);
    }
    process.exit(1);
  }

  process.stdout.write(
    `OK: ${EXPECTED_ROLES.length} roles verified, ${result.checkedFiles.length} file(s) scanned, 0 violations.\n`,
  );
  process.exit(0);
}

const isMain =
  typeof process.argv[1] === 'string' &&
  path.resolve(process.argv[1]) === path.resolve(import.meta.filename);

if (isMain) {
  runCli();
}

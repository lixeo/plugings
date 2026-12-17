import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import {
  EXPECTED_ROLES,
  MAX_PHYSICAL_LINES,
  MAX_SUMMARY_CODE_POINTS,
  REQUIRED_SOUL_HEADINGS,
  checkGroupConfig,
  countPhysicalLines,
  parseArgs,
} from './check-group-config.mjs';

function makeValidSoul(title, summary = '负责该角色的独立职责与协作联动边界。') {
  return [
    `# ${title}`,
    '',
    summary,
    '',
    ...REQUIRED_SOUL_HEADINGS.flatMap((heading) => [heading, '', '- 示例条款。', '']),
  ].join('\n');
}

function createValidFixture(t) {
  const baseDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orca-bots-group-test-'));
  t.after(() => fs.rmSync(baseDir, { recursive: true, force: true }));

  const rootDir = path.join(baseDir, 'orca-bots-group');
  fs.mkdirSync(path.join(rootDir, 'docs'), { recursive: true });
  fs.mkdirSync(path.join(rootDir, 'scripts'), { recursive: true });

  fs.writeFileSync(
    path.join(rootDir, 'README.md'),
    [
      '# Group',
      '',
      'See [Matrix](docs/matrix.md), [Anchor](#top), [External](https://example.com).',
      'Inline code example `[ignored](does-not-exist.md)` and ``[also-ignored](nope.md)``.',
      '```markdown',
      '[fenced-ignored](missing-in-fence.md)',
      '```',
    ].join('\n'),
    'utf8',
  );
  fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), '# Matrix\n\nNormal text: ask-gemini-web.\n', 'utf8');

  for (const role of EXPECTED_ROLES) {
    const roleDir = path.join(rootDir, 'roles', role);
    fs.mkdirSync(roleDir, { recursive: true });
    fs.writeFileSync(path.join(roleDir, 'SOUL.md'), makeValidSoul(role), 'utf8');
  }

  const readmePath = path.join(baseDir, 'README.md');
  fs.writeFileSync(
    readmePath,
    '# Repo\n\nSee [Group](orca-bots-group/README.md) and ask-gemini-web.\n',
    'utf8',
  );

  return { baseDir, rootDir, readmePath };
}

test('parseArgs handles valid flags, equals syntax, and rejects invalid arguments', () => {
  assert.deepEqual(parseArgs([]), {
    root: 'orca-bots-group',
    readme: null,
    noReadme: false,
    denyFile: null,
    help: false,
  });

  assert.deepEqual(
    parseArgs(['--root', 'pkg', '--readme', 'R.md', '--no-readme', '--deny-file', 'deny.txt']),
    {
      root: 'pkg',
      readme: 'R.md',
      noReadme: true,
      denyFile: 'deny.txt',
      help: false,
    },
  );

  assert.deepEqual(parseArgs(['--root=pkg', '--deny-file=d.txt', '--help']), {
    root: 'pkg',
    readme: null,
    noReadme: false,
    denyFile: 'd.txt',
    help: true,
  });

  assert.throws(() => parseArgs(['--root']), /Missing value/);
  assert.throws(() => parseArgs(['--root', '--no-readme']), /Missing value/);
  assert.throws(() => parseArgs(['--deny-file=']), /Missing value/);
  assert.throws(() => parseArgs(['--unknown-flag']), /Unknown argument/);
  assert.throws(() => parseArgs(['positional']), /Unknown argument/);
});

test('valid fixture passes all checks including ignored code blocks and external links', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);
  const res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true, JSON.stringify(res.violations));
  assert.equal(res.violations.length, 0);
});

test('roles directory checks detect missing role, missing SOUL.md, 9th role, and hidden dir', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);

  // Missing role
  fs.rmSync(path.join(rootDir, 'roles', '08-adversarial-verifier'), { recursive: true, force: true });
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  assert.ok(res.violations.some((v) => v.rule === 'roles-missing'));

  // Restore role but remove SOUL.md
  fs.mkdirSync(path.join(rootDir, 'roles', '08-adversarial-verifier'), { recursive: true });
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.ok(res.violations.some((v) => v.rule === 'soul-missing'));

  // Restore SOUL.md, add 9th role and .hidden dir
  fs.writeFileSync(
    path.join(rootDir, 'roles', '08-adversarial-verifier', 'SOUL.md'),
    makeValidSoul('08-adversarial-verifier'),
    'utf8',
  );
  fs.mkdirSync(path.join(rootDir, 'roles', '09-extra-role'), { recursive: true });
  fs.mkdirSync(path.join(rootDir, 'roles', '.hidden'), { recursive: true });

  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  const unexpected = res.violations.filter((v) => v.rule === 'roles-unexpected-entry');
  assert.equal(unexpected.length, 2);
});

test('SOUL.md checks required sections and summary length boundaries (120 pass, 121 fail)', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);
  const soulPath = path.join(rootDir, 'roles', '01-lead', 'SOUL.md');

  // Missing first paragraph
  fs.writeFileSync(
    soulPath,
    ['# 01 Lead', '', ...REQUIRED_SOUL_HEADINGS.map((h) => `${h}\n\n- ok\n`)].join('\n'),
    'utf8',
  );
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.ok(res.violations.some((v) => v.rule === 'soul-summary-missing'));

  // Boundary: exact 120 Unicode code points passes (including astral plane emoji = 1 code point)
  const exact120 = '汉'.repeat(MAX_SUMMARY_CODE_POINTS - 1) + '🚀';
  assert.equal(Array.from(exact120).length, 120);
  fs.writeFileSync(soulPath, makeValidSoul('01 Lead', exact120), 'utf8');
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true, JSON.stringify(res.violations));

  // Boundary: 121 Unicode code points fails
  const over121 = '汉'.repeat(MAX_SUMMARY_CODE_POINTS + 1);
  fs.writeFileSync(soulPath, makeValidSoul('01 Lead', over121), 'utf8');
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.ok(res.violations.some((v) => v.rule === 'soul-summary-too-long'));

  // Missing each required heading
  fs.writeFileSync(soulPath, '# 01 Lead\n\n简短摘要。\n\n## 职责与能力权限\n\n- ok\n', 'utf8');
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  const missingSections = res.violations.filter((v) => v.rule === 'soul-section-missing');
  assert.equal(missingSections.length, REQUIRED_SOUL_HEADINGS.length - 1);
});

test('physical line counting handles empty, trailing newline, no trailing newline, and 800/801 boundary', (t) => {
  assert.equal(countPhysicalLines(''), 0);
  assert.equal(countPhysicalLines('\n'), 1);
  assert.equal(countPhysicalLines('a'), 1);
  assert.equal(countPhysicalLines('a\n'), 1);
  assert.equal(countPhysicalLines('a\nb'), 2);
  assert.equal(countPhysicalLines('a\nb\n'), 2);

  const { rootDir, readmePath } = createValidFixture(t);
  const docPath = path.join(rootDir, 'docs', 'lines.md');

  fs.writeFileSync(docPath, Array(MAX_PHYSICAL_LINES).fill('line').join('\n') + '\n', 'utf8');
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true);

  fs.writeFileSync(docPath, Array(MAX_PHYSICAL_LINES + 1).fill('line').join('\n'), 'utf8');
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.ok(res.violations.some((v) => v.rule === 'line-limit'));
});

test('Markdown relative link checking catches broken links and respects --no-readme', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);

  // Broken relative link inside package
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    '# Matrix\n\n[Broken](../missing-doc.md) and ![Img](missing.png)\n',
    'utf8',
  );
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.violations.filter((v) => v.rule === 'broken-link').length, 2);

  // Fix package link, remove README index link
  fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), '# Matrix\n', 'utf8');
  fs.writeFileSync(readmePath, '# Repo without index link\n', 'utf8');
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.ok(res.violations.some((v) => v.rule === 'readme-index-missing'));

  // --no-readme skips README checks
  res = checkGroupConfig({ root: rootDir, readme: readmePath, noReadme: true });
  assert.equal(res.ok, true);
});

test('desensitization catches every category of path, internal ID, and secret leak', (t) => {
  const cases = [
    ['leak-abs-posix-home', 'path=/' + 'home/alice/project'],
    ['leak-abs-posix-home', 'path=/' + 'Users/bob/work'],
    ['leak-abs-posix-home', 'home=/' + 'home/alice'],
    ['leak-abs-posix-home', 'dir=/' + 'Users/bob'],
    ['leak-abs-win-users', 'dir=C:\\' + 'Users\\alice\\repo'],
    ['leak-abs-win-users', 'dir=D:/' + 'Users/bob/repo'],
    ['leak-abs-wsl-mount', 'wsl=/' + 'mnt/c/work/repo'],
    ['leak-file-uri', 'uri=' + 'file:///tmp/example'],
    ['leak-abs-root', 'sys=/' + 'root/.config/app'],
    ['leak-bot-uuid', 'id=' + 'bot:12345678-1234-1234-1234-123456789abc'],
    ['leak-orca-session-id', 'sid=' + 'orca_session_id:abc-123'],
    ['leak-bot-group-member', 'member=' + 'bot-group-member-9999'],
    ['leak-orca-session-env', 'env ' + 'ORCA_SESSION_ID=1'],
    ['leak-github-token', 'tok=' + 'ghp_' + 'AbCdEf1234567890'],
    ['leak-github-token', 'tok=' + 'gho_' + 'AbCdEf1234567890'],
    ['leak-github-token', 'tok=' + 'ghu_' + 'AbCdEf1234567890'],
    ['leak-github-token', 'tok=' + 'ghs_' + 'AbCdEf1234567890'],
    ['leak-github-token', 'tok=' + 'ghr_' + 'AbCdEf1234567890'],
    ['leak-github-token', 'tok=' + 'github_pat_' + '11ABCDEF_12345678'],
    ['leak-openai-key', 'key=' + 'sk-' + 'proj1234567890abcd'],
    ['leak-aws-key', 'aws=' + 'AKIA' + 'IOSFODNN7EXAMPLE'],
    ['leak-pem-private-key', '-----' + 'BEGIN RSA PRIVATE KEY' + '-----'],
    ['leak-url-credentials', 'https://' + 'alice:supersecret@example.com/repo.git'],
    ['leak-jwt', 'jwt=' + 'eyJ' + 'hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.sig'],
    ['leak-slack-token', 'slack=' + 'xoxb-' + '1234567890-abcdef'],
  ];

  for (const [expectedRule, payload] of cases) {
    const { rootDir, readmePath } = createValidFixture(t);
    fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), `# Test\n\n${payload}\n`, 'utf8');
    const res = checkGroupConfig({ root: rootDir, readme: readmePath });
    assert.equal(res.ok, false, `Expected failure for ${expectedRule}`);
    assert.ok(
      res.violations.some((v) => v.rule === expectedRule),
      `Expected rule ${expectedRule} for payload, got: ${JSON.stringify(res.violations)}`,
    );
  }
});

test('runtime artifact checks catch sensitive files and directories as filesystem entries', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);

  fs.writeFileSync(path.join(rootDir, 'docs', 'hub.sqlite'), 'dummy', 'utf8');
  fs.writeFileSync(path.join(rootDir, 'docs', 'hub.sqlite3'), 'dummy', 'utf8');
  fs.writeFileSync(path.join(rootDir, 'docs', 'hub.sqlite-wal'), 'dummy', 'utf8');
  fs.writeFileSync(path.join(rootDir, 'docs', 'hub.sqlite-shm'), 'dummy', 'utf8');
  fs.writeFileSync(path.join(rootDir, 'docs', 'debug.log'), 'dummy', 'utf8');
  fs.mkdirSync(path.join(rootDir, '.orca'), { recursive: true });
  fs.mkdirSync(path.join(rootDir, 'node_modules'), { recursive: true });
  fs.mkdirSync(path.join(rootDir, '__pycache__'), { recursive: true });

  const res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  const fileViolations = res.violations.filter((v) => v.rule === 'runtime-artifact-file');
  const dirViolations = res.violations.filter((v) => v.rule === 'runtime-artifact-dir');
  assert.equal(fileViolations.length, 5);
  assert.equal(dirViolations.length, 3);
});

test('deny-file ignores blank lines and # comments and flags literal substring matches', (t) => {
  const { baseDir, rootDir, readmePath } = createValidFixture(t);
  const denyFile = path.join(baseDir, 'deny.txt');
  fs.writeFileSync(denyFile, '# Local private terms\n\nSecretProjectCodename\n', 'utf8');

  // Clean fixture passes with deny-file
  let res = checkGroupConfig({ root: rootDir, readme: readmePath, denyFile });
  assert.equal(res.ok, true);

  // Matching term in package fails
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    '# Matrix\n\nLeaked SecretProjectCodename here.\n',
    'utf8',
  );
  res = checkGroupConfig({ root: rootDir, readme: readmePath, denyFile });
  assert.equal(res.ok, false);
  assert.ok(res.violations.some((v) => v.rule === 'leak-deny-term'));
});

test('self script/test exclusion and binary/symlink skipping work without false positives', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);

  // Put synthetic leak text inside self-excluded script/test paths
  fs.writeFileSync(
    path.join(rootDir, 'scripts', 'check-group-config.mjs'),
    `// /home/alice/test orca_session_id:1\n`,
    'utf8',
  );
  fs.writeFileSync(
    path.join(rootDir, 'scripts', 'check-group-config.test.mjs'),
    `// ghp_1234567890abcdef\n`,
    'utf8',
  );
  // Binary file with NUL bytes is skipped
  fs.writeFileSync(path.join(rootDir, 'docs', 'sample.bin'), Buffer.from([0x00, 0x01, 0x02]));
  // Symlink is skipped
  const extLeak = path.join(path.dirname(rootDir), 'outside-secret.txt');
  fs.writeFileSync(extLeak, 'path=/' + 'home/alice/secret\n', 'utf8');
  fs.symlinkSync(extLeak, path.join(rootDir, 'docs', 'link.txt'));

  const res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true, JSON.stringify(res.violations));
});

test('README leak scan runs by default and is skipped when --no-readme is set', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);
  fs.writeFileSync(
    readmePath,
    '# Repo\n\nSee [Group](orca-bots-group/README.md)\nLeaked /' + 'home/alice/private\n',
    'utf8',
  );

  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  assert.ok(res.violations.some((v) => v.rule === 'leak-abs-posix-home'));

  res = checkGroupConfig({ root: rootDir, readme: readmePath, noReadme: true });
  assert.equal(res.ok, true);
});

test('Markdown links escaping repo root or using absolute paths fail with link-outside-repo', (t) => {
  const outerDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orca-bots-group-outer-'));
  t.after(() => fs.rmSync(outerDir, { recursive: true, force: true }));

  // Real file outside repoRoot to ensure existence cannot bypass boundary check
  fs.writeFileSync(path.join(outerDir, 'outside-real.md'), '# Outside\n', 'utf8');

  const repoDir = path.join(outerDir, 'repo');
  const rootDir = path.join(repoDir, 'orca-bots-group');
  fs.mkdirSync(path.join(rootDir, 'docs'), { recursive: true });
  fs.writeFileSync(path.join(rootDir, 'README.md'), '# Group\n', 'utf8');
  for (const role of EXPECTED_ROLES) {
    const roleDir = path.join(rootDir, 'roles', role);
    fs.mkdirSync(roleDir, { recursive: true });
    fs.writeFileSync(path.join(roleDir, 'SOUL.md'), makeValidSoul(role), 'utf8');
  }
  const readmePath = path.join(repoDir, 'README.md');
  fs.writeFileSync(readmePath, '# Repo\n\nSee [Group](orca-bots-group/README.md).\n', 'utf8');

  // Package markdown: relative traversal to real outer file, /etc/hosts traversal, leading / and \
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    [
      '# Matrix',
      '',
      '[EscapeReal](../../../outside-real.md)',
      '[EscapeHosts](../../../../../etc/hosts)',
      '[AbsPosix](/etc/hosts)',
      '[AbsWin](\\etc\\hosts)',
    ].join('\n'),
    'utf8',
  );

  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  const pkgOutside = res.violations.filter((v) => v.rule === 'link-outside-repo');
  assert.equal(pkgOutside.length, 4, JSON.stringify(res.violations));

  // Root README also rejects outside-repo traversal and leading absolute path links
  fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), '# Matrix\n', 'utf8');
  fs.writeFileSync(
    readmePath,
    [
      '# Repo',
      '',
      'See [Group](orca-bots-group/README.md).',
      '[ReadmeEscape](../outside-real.md)',
      '[ReadmeAbs](/etc/hosts)',
    ].join('\n'),
    'utf8',
  );

  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  const readmeOutside = res.violations.filter((v) => v.rule === 'link-outside-repo');
  assert.equal(readmeOutside.length, 2, JSON.stringify(res.violations));
});

test('CommonMark fence parsing prevents line-start triple-backtick inline code from hiding content', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);

  // Line-start ```inline``` must NOT start a fenced block and must NOT hide broken links
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    [
      '# Matrix',
      '',
      '```inline-code``` and [BrokenSameLine](missing-same.md)',
      '[BrokenAfter](missing-after.md)',
      '~~~`info-with-backticks`',
      '[IgnoredInTildeFence](missing-in-tilde.md)',
      '~~~',
      '[BrokenAfterTilde](missing-after-tilde.md)',
    ].join('\n'),
    'utf8',
  );

  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  const broken = res.violations.filter((v) => v.rule === 'broken-link');
  assert.equal(broken.length, 3, JSON.stringify(res.violations));

  // Line-start ```inline``` in SOUL.md must NOT hide subsequent required section headings
  fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), '# Matrix\n', 'utf8');
  const soulWithInlineTicks = [
    '# 01-lead',
    '',
    '负责该角色的独立职责与协作联动边界。',
    '',
    ...REQUIRED_SOUL_HEADINGS.slice(0, -1).flatMap((heading) => [heading, '', '- 示例条款。', '']),
    '```inline-snippet```',
    REQUIRED_SOUL_HEADINGS[REQUIRED_SOUL_HEADINGS.length - 1],
    '',
    '- 禁止越权。',
    '',
  ].join('\n');
  fs.writeFileSync(path.join(rootDir, 'roles', '01-lead', 'SOUL.md'), soulWithInlineTicks, 'utf8');

  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true, JSON.stringify(res.violations));
});

test('deny-file still scans self-excluded script and test files while builtin LEAK_RULES stay skipped', (t) => {
  const { baseDir, rootDir, readmePath } = createValidFixture(t);
  const denyFile = path.join(baseDir, 'deny.txt');
  fs.writeFileSync(denyFile, 'PrivateBotCodename\n', 'utf8');

  fs.writeFileSync(
    path.join(rootDir, 'scripts', 'check-group-config.mjs'),
    '// /' + 'home/alice/synthetic PrivateBotCodename\n',
    'utf8',
  );
  fs.writeFileSync(
    path.join(rootDir, 'scripts', 'check-group-config.test.mjs'),
    '// ghp_1234567890abcdef PrivateBotCodename\n',
    'utf8',
  );

  // Without deny-file, built-in rules remain skipped on self script/test files
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true, JSON.stringify(res.violations));

  // With deny-file, both self script and test files are scanned and flagged only for leak-deny-term
  res = checkGroupConfig({ root: rootDir, readme: readmePath, denyFile });
  assert.equal(res.ok, false);
  assert.equal(res.violations.length, 2, JSON.stringify(res.violations));
  assert.ok(res.violations.every((v) => v.rule === 'leak-deny-term'));
});

test('leak-abs-posix-home blocks trailing-slash-free paths without false positives on placeholders', (t) => {
  const { rootDir, readmePath } = createValidFixture(t);

  // Safe placeholders and tilde paths pass
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    '# Matrix\n\nUse ~/.orca/bots/<bot-name>/ or /home/<user> or /Users/<user>.\n',
    'utf8',
  );
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true, JSON.stringify(res.violations));

  // Trailing-slash-free /home/alice and /Users/bob fail
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    '# Matrix\n\nLeaked `/' + 'home/alice` and (/' + 'Users/bob)\n',
    'utf8',
  );
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  assert.ok(res.violations.some((v) => v.rule === 'leak-abs-posix-home'));
});

test('resolveRepoLinkTarget rejects Windows drives, UNC/protocol-relative paths, and file URIs while allowing external schemes', (t) => {
  const disallowedTargets = [
    'C:/Windows/win.ini',
    'C:\\Windows\\win.ini',
    'C:secret.txt',
    'C%3A/Windows/win.ini',
    '\\\\server\\share\\file.md',
    '//server/share/file.md',
    '//etc/hosts',
    '///etc/hosts',
    'file:///etc/hosts',
    'FILE:///etc/hosts',
    'file%3A///etc/hosts',
  ];

  for (const target of disallowedTargets) {
    const { rootDir, readmePath } = createValidFixture(t);
    fs.writeFileSync(
      path.join(rootDir, 'docs', 'matrix.md'),
      `# Matrix\n\n[Bad](${target})\n`,
      'utf8',
    );
    const res = checkGroupConfig({ root: rootDir, readme: readmePath });
    assert.equal(res.ok, false, `Expected failure for target: ${target}`);
    const outsideViolations = res.violations.filter((v) => v.rule === 'link-outside-repo');
    assert.equal(
      outsideViolations.length,
      1,
      `Expected link-outside-repo for target ${target}, got: ${JSON.stringify(res.violations)}`,
    );
    assert.ok(
      outsideViolations[0].message.includes(target),
      `Expected violation message to include ${target}, got: ${outsideViolations[0].message}`,
    );
    assert.equal(
      res.violations.some((v) => v.rule === 'broken-link'),
      false,
      `Target ${target} should fail as link-outside-repo, not broken-link`,
    );
  }

  // Legitimate external links remain allowed
  const { rootDir, readmePath } = createValidFixture(t);
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    '# Matrix\n\nSee [Web](https://example.com) and [Mail](mailto:user@example.com).\n',
    'utf8',
  );
  const allowedRes = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(allowedRes.ok, true, JSON.stringify(allowedRes.violations));
  assert.equal(allowedRes.violations.length, 0);
});

test('root README relative link check catches any missing relative target while skipping external and anchor links', (t) => {
  const { baseDir, rootDir, readmePath } = createValidFixture(t);
  fs.mkdirSync(path.join(baseDir, 'other-plugin'), { recursive: true });
  fs.writeFileSync(path.join(baseDir, 'other-plugin', 'README.md'), '# Other\n', 'utf8');

  // Valid link to another plugin + external + anchor passes
  fs.writeFileSync(
    readmePath,
    [
      '# Repo',
      '',
      'See [Group](orca-bots-group/README.md), [Other](other-plugin/README.md),',
      '[Anchor](#repo), [Web](https://github.com/lixeo/bots-context-hub).',
    ].join('\n'),
    'utf8',
  );
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, true, JSON.stringify(res.violations));

  // Missing relative link outside orca-bots-group/ fails with broken-link
  fs.writeFileSync(
    readmePath,
    [
      '# Repo',
      '',
      'See [Group](orca-bots-group/README.md) and [Missing](other-plugin/missing.md).',
    ].join('\n'),
    'utf8',
  );
  res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  const broken = res.violations.filter((v) => v.rule === 'broken-link');
  assert.equal(broken.length, 1, JSON.stringify(res.violations));
  assert.ok(broken[0].message.includes('other-plugin/missing.md'));
});

test('legacy-reference catches migrated relative paths, old subpaths, old CLI path, and legacy group placeholder', (t) => {
  const hub = 'bots-context' + '-hub';
  const legacyCases = [
    ['package', `See [Old](..${'/'}${hub}/docs/bots-group-l1-l2-playbook.md)`],
    ['package', `See [Stub](..${'/'}${hub}/README.md)`],
    ['package', `Win stub: ..\\${hub}\\README.md`],
    ['package', `Win nested: ..\\..\\${hub}\\docs\\bots-group-l1-l2-playbook.md`],
    ['package', `CLI path: ${hub}/${'mcp'}/${'cli.mjs'}`],
    ['package', `Win CLI path: ${hub}\\${'mcp'}\\${'cli.mjs'}`],
    ['package', `Dir: ~/.orca/bots/${'group-' + 'orca'}/context/topic/a.md`],
    ['readme', `Broken ref: ${hub}/docs/bots-group-l1-l2-playbook.md`],
    ['readme', `Win ref: ${hub}\\docs\\bots-group-l1-l2-playbook.md`],
    ['readme', `Broken skill: ${hub}/skills/bots-group-context-discipline/SKILL.md`],
    ['readme', `Win skill: ${hub}\\skills\\bots-group-context-discipline\\SKILL.md`],
    ['readme', `Old dir: ~/.orca/bots/${'group-' + 'orca'}/context/a.md`],
  ];

  for (const [target, payload] of legacyCases) {
    const { rootDir, readmePath } = createValidFixture(t);
    if (target === 'package') {
      fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), `# Matrix\n\n${payload}\n`, 'utf8');
    } else {
      fs.writeFileSync(
        readmePath,
        `# Repo\n\nSee [Group](orca-bots-group/README.md).\n${payload}\n`,
        'utf8',
      );
    }
    const res = checkGroupConfig({ root: rootDir, readme: readmePath });
    assert.equal(res.ok, false, `Expected failure for payload: ${payload}`);
    const legacyViolations = res.violations.filter((v) => v.rule === 'legacy-reference');
    assert.equal(
      legacyViolations.length,
      1,
      `Expected exactly 1 legacy-reference for "${payload}", got: ${JSON.stringify(res.violations)}`,
    );
  }

  // Canonical external URLs and root README stub link bots-context-hub/README.md must pass
  const { baseDir, rootDir, readmePath } = createValidFixture(t);
  fs.mkdirSync(path.join(baseDir, hub), { recursive: true });
  fs.writeFileSync(path.join(baseDir, hub, 'README.md'), '# Redirect\n', 'utf8');
  fs.writeFileSync(
    path.join(rootDir, 'docs', 'matrix.md'),
    [
      '# Matrix',
      '',
      `[Playbook](https://github.com/lixeo/${hub}/blob/main/docs/bots-group-l1-l2-playbook.md)`,
      `[DirectDoc](https://github.com/lixeo/${hub}/docs/bots-group-l1-l2-playbook.md)`,
      `[Skill](https://github.com/lixeo/${hub}/blob/main/skills/bots-group-context-discipline/SKILL.md)`,
      'Fallback: `<shared-context-dir>/topic/a.md` and `~/.orca/context-hub/bin/cli-shim.mjs`.',
    ].join('\n'),
    'utf8',
  );
  fs.writeFileSync(
    readmePath,
    `# Repo\n\nSee [Group](orca-bots-group/README.md) and [Redirect](${hub}/README.md).\n`,
    'utf8',
  );
  const cleanRes = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(cleanRes.ok, true, JSON.stringify(cleanRes.violations));
});

test('legacy-wording catches deprecated budget phrases, allows larger numbers, and skips self script/test files', (t) => {
  const wordingPayloads = [
    '400' + ' 字',
    '400' + '字',
    '预算 ' + '400' + ' 字以内',
    '限制' + '400' + '字',
    '使用' + '微' + '格式输出',
  ];

  for (const payload of wordingPayloads) {
    const { rootDir, readmePath } = createValidFixture(t);
    fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), `# Matrix\n\n${payload}\n`, 'utf8');
    const res = checkGroupConfig({ root: rootDir, readme: readmePath });
    assert.equal(res.ok, false, `Expected failure for payload: ${payload}`);
    assert.ok(
      res.violations.some((v) => v.rule === 'legacy-wording'),
      `Expected legacy-wording for "${payload}", got: ${JSON.stringify(res.violations)}`,
    );
  }

  // Leading digit boundary prevents false positives on numbers ending with 400
  for (const allowedPayload of ['1400 字', '5400字', '上限 1400 字', '全文约 5400字']) {
    const { rootDir, readmePath } = createValidFixture(t);
    fs.writeFileSync(path.join(rootDir, 'docs', 'matrix.md'), `# Matrix\n\n${allowedPayload}\n`, 'utf8');
    const res = checkGroupConfig({ root: rootDir, readme: readmePath });
    assert.equal(
      res.ok,
      true,
      `Expected "${allowedPayload}" to pass without legacy-wording, got: ${JSON.stringify(res.violations)}`,
    );
  }

  // Root README is also scanned for legacy-wording
  const { rootDir, readmePath } = createValidFixture(t);
  fs.writeFileSync(
    readmePath,
    `# Repo\n\nSee [Group](orca-bots-group/README.md) with ${'400' + ' 字'}${'微' + '格式'}.\n`,
    'utf8',
  );
  let res = checkGroupConfig({ root: rootDir, readme: readmePath });
  assert.equal(res.ok, false);
  assert.ok(res.violations.some((v) => v.rule === 'legacy-wording'));

  // Self-excluded script/test files skip built-in legacy scans
  const { rootDir: selfRoot, readmePath: selfReadme } = createValidFixture(t);
  fs.writeFileSync(
    path.join(selfRoot, 'scripts', 'check-group-config.mjs'),
    `// ${'400' + ' 字'} ${'微' + '格式'} ${'group-' + 'orca'}\n`,
    'utf8',
  );
  res = checkGroupConfig({ root: selfRoot, readme: selfReadme });
  assert.equal(res.ok, true, JSON.stringify(res.violations));
});

test('real repository integration check passes with zero violations on current worktree', () => {
  const realRoot = path.resolve(import.meta.dirname, '..');
  const realReadme = path.resolve(realRoot, '..', 'README.md');
  const res = checkGroupConfig({ root: realRoot, readme: realReadme });
  assert.equal(res.ok, true, JSON.stringify(res.violations, null, 2));
  assert.equal(res.violations.length, 0);
  assert.ok(res.checkedFiles.length >= 18, `Expected >= 18 checked files, got ${res.checkedFiles.length}`);
});

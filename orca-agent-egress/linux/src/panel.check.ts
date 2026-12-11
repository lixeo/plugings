import { defineCheck } from 'orca/testing'

export default defineCheck({
  defaults: {
    settings: {
      strict: false, runtimePath: '', stateDirectory: '',
      policy: '{"version":1,"global":"block","upstreams":{},"agents":{}}',
    },
  },
  mixed: {
    requests: {
      'egress.status': {
        strict: true, configured: true, updating: false, backend: 'verified-for-launch',
        global: 'shared', overrides: { antigravity: 'dedicated', dsh: 'block' },
        sessions: [
          { id: 'cli-1', agent: 'codex', binding: 'enforced', upstream: 'shared', source: 'global', egress: 'proxy-ready' },
          { id: 'cli-2', agent: 'antigravity', binding: 'enforced', upstream: 'dedicated', source: 'override', egress: 'proxy-authentication' },
          { id: 'cli-3', agent: 'dsh', binding: 'awaiting-runtime', egress: 'awaiting-runtime' },
        ],
        upstreams: [
          { id: 'shared', state: 'ready' },
          { id: 'dedicated', state: 'blocked', reason: 'proxy-authentication' },
        ],
      },
    },
  },
})

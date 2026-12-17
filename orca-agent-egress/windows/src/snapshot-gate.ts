export type SnapshotHandle<T> = { seq: number; promise: Promise<T> }

export type SnapshotGate = {
  read<T>(refresh: boolean, request: () => Promise<T>): SnapshotHandle<T>
  begin(): number
  accept(seq: number): boolean
}

export function createSnapshotGate(): SnapshotGate {
  let sequence = 0
  let applied = 0
  let inFlight: { refresh: boolean; handle: SnapshotHandle<unknown> } | null = null
  return {
    read<T>(refresh: boolean, request: () => Promise<T>): SnapshotHandle<T> {
      if (inFlight?.refresh === refresh) return inFlight.handle as SnapshotHandle<T>
      const seq = ++sequence
      const promise = request()
      const handle = { seq, promise }
      inFlight = { refresh, handle }
      const clear = () => { if (inFlight?.handle === handle) inFlight = null }
      promise.then(clear, clear)
      return handle
    },
    begin() {
      inFlight = null
      return ++sequence
    },
    accept(seq: number) {
      if (seq < applied) return false
      applied = seq
      return true
    }
  }
}

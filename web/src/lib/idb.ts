// What the page keeps on the device, by key. Nothing here throws: a device that keeps nothing says so.
const NAME = 'page'
const STORE = 'kept'
/** WebKit can leave a request without any answer. */
const SILENT_MS = 5_000

let opened: Promise<IDBDatabase> | null = null

const answer = <T>(request: IDBRequest<T>) => new Promise<T>((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('IndexedDB does not answer')), SILENT_MS)
  request.onsuccess = () => { clearTimeout(timer); resolve(request.result) }
  request.onerror = () => { clearTimeout(timer); reject(request.error ?? new Error('IndexedDB')) }
})

function open(): Promise<IDBDatabase> {
  if (opened) return opened
  const request = indexedDB.open(NAME, 1)
  request.onupgradeneeded = () => request.result.createObjectStore(STORE)
  const opening = answer(request).then((db) => {
    // closed under us, or in the way of a deletion: the next call opens again
    db.onclose = () => { opened = null }
    db.onversionchange = () => { db.close(); opened = null }
    return db
  })
  opened = opening
  opening.catch(() => { if (opened === opening) opened = null })
  return opening
}

async function run<T>(mode: IDBTransactionMode, ask: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open()
  try {
    const all = db.transaction(STORE, mode)
    const result = await answer(ask(all.objectStore(STORE)))
    // a write counts once its transaction is through: the disk can still be full
    if (mode === 'readwrite') await new Promise<void>((resolve, reject) => { all.oncomplete = () => resolve(); all.onabort = () => reject(all.error ?? new Error('IndexedDB')) })
    return result
  } catch (e) {
    opened = null
    db.close()
    throw e
  }
}

export const idbGet = <T>(key: string): Promise<T | null> => run('readonly', (s) => s.get(key) as IDBRequest<T | undefined>).then((v) => v ?? null, () => null)
/** true = it is kept */
export const idbSet = (key: string, value: unknown): Promise<boolean> => run('readwrite', (s) => s.put(value, key)).then(() => true, () => false)
export const idbDel = (key: string): Promise<boolean> => run('readwrite', (s) => s.delete(key)).then(() => true, () => false)
/** Every key that starts like this; null = the device did not say. */
export const idbKeys = (prefix: string): Promise<string[] | null> =>
  run('readonly', (s) => s.getAllKeys(IDBKeyRange.bound(prefix, `${prefix}\uffff`))).then((keys) => keys.map(String), () => null)

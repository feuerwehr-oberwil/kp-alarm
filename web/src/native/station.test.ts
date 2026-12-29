import { describe, expect, it } from 'vitest'
import { stationAddress } from './station'

describe('stationAddress', () => {
  it('takes a bare host, an address or any link of the station', () => {
    expect(stationAddress('alarm.feuerwehr.ch')).toBe('https://alarm.feuerwehr.ch')
    expect(stationAddress(' https://alarm.feuerwehr.ch/ ')).toBe('https://alarm.feuerwehr.ch')
    expect(stationAddress('https://alarm.feuerwehr.ch/crew#secret')).toBe('https://alarm.feuerwehr.ch')
    expect(stationAddress('alarm.feuerwehr.ch:8443/x')).toBe('https://alarm.feuerwehr.ch:8443')
  })
  it('takes plain http only for this machine', () => {
    expect(stationAddress('http://localhost:8100/crew')).toBe('http://localhost:8100')
  })
  it('refuses everything that is not a public https address', () => {
    for (const text of ['', '   ', 'feuerwehr', 'http://alarm.feuerwehr.ch', 'javascript:alert(1)', 'mailto:a@b.ch'])
      expect(stationAddress(text), text).toBeNull()
  })
})

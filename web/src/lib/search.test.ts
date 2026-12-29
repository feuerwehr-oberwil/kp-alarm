import { expect, it } from 'vitest'
import { finder } from './search'

it.each([
  ['Mueller', 'Müller Anna', true], ['Müller', 'Mueller Anna', true], ['celine', 'Muster Céline', true],
  ['Widemr', 'Widmer Beat', true], ['Widme', 'Widmer Beat', true], ['Wid', 'Wdimer Beat', false], ['idmr', 'Widmer Beat', false],
  ['', 'Widmer Beat', true], ['widmer b', 'Widmer Beat', true],
])('«%s» against «%s»: %s', (typed, name, found) => expect(finder(typed)(name)).toBe(found))

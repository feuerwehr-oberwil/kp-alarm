import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { FOLDER, SOURCE_KEY, writeStation } from './station.mjs'

/** What the first admin runs on the server. */
function adminLink(name: string): string {
  const env = JSON.parse(readFileSync(join(FOLDER, 'env.json'), 'utf-8')) as Record<string, string>
  const said = execFileSync('uv', ['run', 'python', '-m', 'app.admin', name], { cwd: '../server', env: { ...process.env, ...env }, encoding: 'utf-8' })
  return /http\S+/.exec(said)?.[0] ?? ''
}
const step = (page: Page, id: string) => page.locator(`[data-step=${id}]`)

test('from the first admin to an alarm that is answered', async ({ page: admin, browser }) => {
  await admin.goto('/admin')
  await expect(admin.getByLabel('Mailadresse')).toBeVisible()
  const link = adminLink('Muster Anna')
  await admin.goto('about:blank')
  await admin.goto(link)
  await expect(admin).toHaveURL((url) => url.hash === '')
  await admin.getByRole('button', { name: 'Anmelden' }).click()
  await expect(step(admin, 'people')).toContainText('8in der Liste')
  await expect(step(admin, 'phones')).toHaveAttribute('data-weak', 'true')

  // a personal link for one member, who signs in with it in their own browser
  await step(admin, 'phones').getByRole('button', { name: '8 ansehen' }).click()
  await admin.getByLabel('Person suchen').fill('Muster Eav')
  await admin.getByLabel('Person suchen').fill('muster eva')
  await admin.getByRole('button', { name: /^Muster Eva/ }).click()
  const made = admin.waitForResponse('**/api/admin/invites')
  await admin.getByRole('dialog').getByRole('button', { name: 'Einladen' }).click()
  const [{ url }] = await (await made).json() as { url: string }[]
  await expect(admin.getByAltText('QR-Code')).toBeVisible()
  const member = await (await browser.newContext({ viewport: { width: 393, height: 852 } })).newPage()
  await member.goto(url)
  await member.getByRole('button', { name: 'Nur im Browser anmelden' }).click()
  await expect(member.getByRole('heading', { name: 'Hallo Eva' })).toBeVisible()
  expect((await member.request.get('/api/admin/people')).status()).toBe(401)
  // the part of a phone: it registers with a push token
  const registered = await member.request.put('/api/crew/devices/phone-of-eva', { data: { platform: 'android', push_token: 'made-up', payload_key: Buffer.alloc(32, 7).toString('base64'), app_version: '1', checks: { notifications: true, loud: true, battery: true, location: true } } })
  expect(registered.ok()).toBe(true)

  // she rings from now on
  await admin.reload()
  const eva = admin.getByRole('listitem').filter({ hasText: 'Muster Eva' })
  await expect(eva).toContainText('ausgeschaltet')
  await eva.getByRole('button', { name: 'An', exact: true }).click()
  await expect(eva.locator('[data-phone=ready]')).toBeVisible()

  // an alarm by hand, and her answer
  await admin.getByRole('button', { name: 'Übersicht' }).click()
  await admin.getByRole('button', { name: 'Alarm auslösen' }).click()
  await admin.getByRole('button', { name: 'Gruppe Nord · 8' }).click()
  await admin.getByRole('button', { name: 'Vorlagen' }).click()
  await admin.getByRole('button', { name: 'Nachalarm' }).click()
  await admin.getByRole('button', { name: '1 Telefon alarmieren' }).click()
  await admin.getByRole('button', { name: 'Alarmieren', exact: true }).click()
  await expect(admin.locator('[data-outcome=partial]')).toBeVisible()
  await member.reload()
  // both answers stand at the thumb, also on a very small phone and on one lying on its side
  for (const size of [{ width: 320, height: 480 }, { width: 640, height: 320 }, { width: 393, height: 852 }]) {
    await member.setViewportSize(size)
    for (const name of [/Ich komme(?! nicht)/, /Ich komme nicht/]) await expect(member.getByRole('button', { name })).toBeInViewport({ ratio: 1 })
  }
  await member.getByRole('button', { name: /Ich komme(?! nicht)/ }).click()
  await expect(admin.getByRole('dialog').getByText('kommt', { exact: true })).toBeVisible({ timeout: 12_000 })
  await admin.keyboard.press('Escape')
  await expect(admin.getByRole('region', { name: 'Letzter Alarm' })).toContainText('1 kommt')

  // a test rings her too, asks for no answer, and is not the last alarm
  await admin.getByRole('button', { name: 'Testalarm' }).click()
  await admin.getByRole('button', { name: 'Gruppe Nord · 8' }).click()
  await admin.getByRole('button', { name: '1 Telefon alarmieren' }).click()
  await admin.getByRole('button', { name: 'Test senden' }).click()
  await expect(admin.locator('[data-outcome=partial]')).toBeVisible()
  await member.reload()
  await expect(member.getByText('Niemand muss kommen')).toHaveCount(1)
  await expect(member.getByRole('button', { name: /Ich komme/ })).toHaveCount(0)
  await member.getByRole('button', { name: 'Gehört' }).click()
  await expect(admin.getByRole('dialog').getByText(/^1 gehört/)).toBeVisible({ timeout: 12_000 })
  await admin.keyboard.press('Escape')
  // the closing sheet goes one step back in the history, which would abort a reload
  await admin.waitForFunction(() => history.state === null)
  await admin.reload()
  await expect(admin.getByRole('region', { name: 'Letzter Alarm' })).toContainText('Nachalarm')
  await expect(step(admin, 'intake')).toContainText('Von Hand')

  // an officer orders from their own page: only who is available, then the whole group after all
  const people = await (await admin.request.get('/api/admin/people')).json() as { person_id: string; name: string }[]
  const invited = await admin.request.post('/api/admin/invites', { data: { operation_id: crypto.randomUUID(), person_id: people.find((p) => p.name === 'Muster Anna')?.person_id } })
  const [{ url: officerLink }] = await invited.json() as { url: string }[]
  const officer = await (await browser.newContext({ viewport: { width: 393, height: 852 } })).newPage()
  await officer.goto(officerLink)
  await officer.getByRole('button', { name: 'Nur im Browser anmelden' }).click()
  await expect(member.getByRole('button', { name: 'Alarm auslösen' })).toHaveCount(0)
  await member.request.put('/api/crew/status', { data: { available: false, until: null, source: 'manual', at: new Date().toISOString() } })
  await officer.getByRole('button', { name: 'Alarm auslösen' }).click()
  await officer.getByRole('button', { name: /^Wen/ }).click()
  await officer.getByRole('button', { name: 'Nur Verfügbare' }).click()
  await officer.getByRole('button', { name: /^An/ }).click()
  await officer.getByRole('button', { name: 'Gruppe Nord · 7 von 8' }).click()
  await officer.getByRole('button', { name: 'Vorlagen' }).click()
  await officer.getByRole('button', { name: 'Ablösung' }).click()
  await expect(officer.getByRole('button', { name: '0 Telefone alarmieren' })).toBeDisabled()
  await officer.getByRole('button', { name: 'Ganze Gruppe', exact: true }).click()
  await officer.getByRole('button', { name: '1 Telefon alarmieren' }).click()
  await officer.getByRole('button', { name: 'Alarmieren', exact: true }).click()
  await officer.getByRole('button', { name: 'Wer kommt' }).click()
  await expect(officer.getByRole('heading', { name: 'Ablösung' })).toBeVisible()

  // a lost phone
  await admin.getByRole('button', { name: 'Leute' }).click()
  await admin.getByRole('button', { name: /^Muster Eva/ }).click()
  await admin.getByRole('button', { name: 'Telefon abmelden (Android)' }).click()
  await admin.getByRole('alertdialog').getByRole('button', { name: 'Abmelden' }).click()
  await expect(admin.getByRole('dialog').getByText('kein Telefon').first()).toBeVisible()
  await member.reload()
  await expect(member.getByText('Du bist nicht angemeldet')).toBeVisible()
})

test('a source brings an alarm, and a short file waits for the admin', async ({ page }) => {
  await page.goto(adminLink('Beispiel Max'))
  await page.getByRole('button', { name: 'Anmelden' }).click()
  await expect(step(page, 'people')).toBeVisible()
  const headers = { Authorization: `Bearer ${SOURCE_KEY}` }
  const brought = await page.request.put('/api/intake/alarms/2030-1', { headers, data: { title: 'Brand klein', address: 'Lindenweg 4', text: '', lat: null, lng: null, codes: ['nord'], kind: 'alarm', dispatched_at: new Date().toISOString() } })
  expect(brought.ok(), await brought.text()).toBe(true)
  await page.getByRole('button', { name: 'Alarme', exact: true }).click()
  // whom another system addressed: one person of the list, and an id that nobody has
  const compared = await page.request.post('/api/intake/alarms/2030-1/compare', { headers, data: { provider: 'musterdorf', ids: ['3', 'x-99'] } })
  expect(compared.ok(), await compared.text()).toBe(true)
  // as the link in a notice opens it
  const { alarm_id } = await brought.json() as { alarm_id: string }
  await page.goto(`/admin?alarm=${alarm_id}`)
  await expect(page.getByRole('dialog')).toContainText('Nr. 2030-1')
  await page.getByRole('button', { name: '2 nur in Musterdorf' }).click()
  const comparison = page.getByRole('region', { name: 'Musterdorf hat auch erreicht' })
  await expect(comparison).toContainText('Beispiel Max')
  await expect(comparison).toContainText('Hier nicht in der Liste')
  await page.keyboard.press('Escape')

  writeStation(['1', '2'])
  await page.getByRole('button', { name: 'Verbindungen' }).click()
  await page.getByRole('button', { name: 'Jetzt lesen' }).click()
  await expect(page.locator('[data-file=groups]')).toContainText('zurückgehalten')
  await expect(page.locator('[data-file=groups]')).toContainText('würden wegfallen')
  await page.getByRole('button', { name: 'Übersicht' }).click()
  await expect(step(page, 'people')).toContainText('1 Datei wartet')
  await step(page, 'people').getByRole('button', { name: 'Gruppen prüfen' }).click()
  await page.getByRole('button', { name: 'Trotzdem übernehmen' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Trotzdem übernehmen' }).click()
  await expect(page.locator('[data-file=groups]')).toContainText('übernommen')
  await page.getByRole('banner').getByRole('button', { name: 'Abmelden' }).click()
  await expect(page.getByLabel('Mailadresse')).toBeVisible()
})

test('the privacy page is open to everybody', async ({ page }) => {
  await page.goto('/datenschutz')
  await expect(page.getByRole('heading', { name: 'Dein Standort' })).toBeVisible()
})

import { expect, test } from '@playwright/test'

test.use({ viewport: { width: 1280, height: 900 } })

test('S01 pending offer, takeover, private assist and open repair', async ({ page }) => {
	const errors: string[] = []
	page.on('pageerror', error => errors.push(error.message))
	await page.goto('/ops')
	await expect(page.getByRole('heading', { name: 'Pending handoffs' })).toBeVisible()
	await expect(page.getByText(/Caller reports persistent heat loss/)).toBeVisible()
	await page.keyboard.press('Tab')
	await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
	await page.keyboard.press('Tab')
	await expect(page.getByRole('link', { name: /Heating repair/ })).toBeFocused()
	await page.keyboard.press('Enter')
	await expect(page.getByRole('heading', { name: 'Case workspace' })).toBeFocused()
	await expect(page.getByRole('heading', { name: 'Pending call offer' })).toBeVisible()
	await expect(page.getByText(/Technician reset the heater/)).toBeVisible()

	const consent = page.getByRole('checkbox', { name: /Allow live assistance/ })
	await consent.focus()
	await page.keyboard.press('Space')
	await expect(consent).toBeChecked()
	await page.keyboard.press('Tab')
	await expect(page.getByRole('button', { name: 'Accept Call' })).toBeFocused()
	const accepted = page.waitForRequest('**/calls/call-s01/accept')
	await Promise.all([
		expect(page.getByText('Ringing staff phone')).toBeVisible(),
		page.keyboard.press('Enter'),
	])
	expect((await accepted).postDataJSON()).toMatchObject({ allowLiveAssist: true, expectedVersion: 7 })
	await expect(page.getByText('Connected', { exact: true })).toBeVisible()
	await expect(page.getByText('Is the heating repair still open?')).toBeVisible()
	await expect(page.getByText('Is the heating', { exact: true })).toHaveCount(0)
	await expect(page.getByText('The fault returned after the previous reset.')).toBeVisible()
	await expect(page.getByRole('link', { name: 'S01 prior repair' }).last()).toHaveAttribute('href', '#source-evidence-prior-reset')

	await page.getByRole('button', { name: 'Pause Assist' }).click()
	await expect(page.getByText(/Assist paused/)).toBeVisible()
	const lookup = page.locator('details').filter({ hasText: 'Request lookup' })
	await lookup.locator('summary').click()
	await lookup.getByLabel('Question').fill('What happened after the last reset?')
	await lookup.getByRole('button', { name: 'Request lookup' }).click()
	await expect(page.getByText('Action accepted.')).toBeVisible()

	const observation = page.locator('details').filter({ hasText: 'Record observation' })
	await observation.locator('summary').click()
	await observation.getByLabel('Observation kind').fill('technician_finding')
	await observation.getByLabel('Source reference').fill('technician-visit')
	await observation.getByLabel('Finding').fill('A replacement part is still needed.')
	await observation.getByRole('button', { name: 'Record observation' }).click()
	await expect(page.getByText('A replacement part is still needed.')).toBeVisible()

	const edit = page.locator('details').filter({ hasText: 'Update work: Heating repair' })
	await edit.locator('summary').click()
	await edit.getByLabel('Work status').selectOption('waiting')
	await page.route('**/actions', (route) => route.fulfill({ status: 409, json: { error: { code: 'stale', message: 'Stale case.' } } }), { times: 1 })
	const reload = page.waitForResponse(response => response.url().endsWith('/api/ops/cases/case-s01') && response.request().method() === 'GET')
	await edit.getByRole('button', { name: 'Update work: Heating repair' }).click()
	await reload
	await expect(page.getByRole('alert')).toHaveText(/Case changed and was refreshed/)
	await expect(edit.getByLabel('Work status')).toHaveValue('waiting')
	await edit.getByRole('button', { name: 'Update work: Heating repair' }).click()
	await expect(page.getByText('waiting', { exact: true })).toBeVisible()
	await expect(page.locator('dl').getByText('Open', { exact: true })).toBeVisible()
	await expect(page.getByText('Berlin Property Management · Blocks closure')).toBeVisible()
	expect(await page.locator('body').evaluate(body => body.scrollWidth)).toBeLessThanOrEqual(1280)
	expect(errors).toEqual([])
})

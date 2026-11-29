import { expect, test } from '@playwright/test'

test.use({ viewport: { width: 390, height: 844 } })

test('S09 guest reports, retries a failed turn, then sees confirmed closure', async ({ page }) => {
	await page.goto('/help')
	await expect(page.getByRole('heading', { name: 'Get Help' })).toBeVisible()
	await page.keyboard.press('Tab')
	await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
	await page.keyboard.press('Tab')
	await expect(page.getByRole('link', { name: 'Report an issue' })).toBeFocused()
	await page.keyboard.press('Enter')
	await expect(page.getByRole('heading', { name: 'Report an issue' })).toBeFocused()
	await page.getByLabel('Issue type').selectOption('internet')
	await page.getByLabel('What happened?').fill('Internet is down before my work call. I already rebooted.')
	await page.getByRole('button', { name: 'Send report' }).click()
	await expect(page.getByText(/FRITZ!Box 5590 Fiber/)).toBeVisible()
	await expect(page.getByText('Guest Communication', { exact: true })).toBeVisible()
	await page.getByRole('button', { name: 'Call Support' }).click()
	await expect(page.getByRole('link', { name: /^Call \+/ })).toHaveAttribute('href', /^tel:\+/)
	await expect(page.getByText(/Expires/)).toBeVisible()

	await page.route('**/turns', (route) => route.fulfill({
		status: 503, json: { error: { code: 'retry', message: 'Try again shortly.' } },
	}), { times: 1 })
	await page.getByLabel('Your message').fill('Internet is working again.')
	await page.getByRole('button', { name: 'Send message' }).click()
	await expect(page.getByRole('alert')).toHaveText('Try again shortly.')
	await expect(page.getByLabel('Your message')).toHaveValue('Internet is working again.')
	await page.getByRole('button', { name: 'Send message' }).click()
	await expect(page.getByText('Closed', { exact: true })).toBeVisible()
	await expect(page.getByText(/confirmed your connection/)).toBeVisible()
	await page.reload()
	await expect(page.getByText('Closed', { exact: true })).toBeVisible()
	expect(await page.locator('body').evaluate((body) => body.scrollWidth)).toBeLessThanOrEqual(390)
})

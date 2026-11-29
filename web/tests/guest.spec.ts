import { expect, test } from '@playwright/test'

test.use({ viewport: { width: 390, height: 844 } })

test('S09 guest reports on one-page hub, retries a failed turn, then sees confirmed closure', async ({ page }) => {
	const errors: string[] = []
	page.on('pageerror', error => errors.push(error.message))

	await page.goto('/')
	await expect(page.getByRole('heading', { name: 'Get Help' })).toBeVisible()
	await expect(page.getByRole('heading', { name: 'Report an issue' })).toBeVisible()
	await expect(page.getByRole('heading', { name: 'Support by phone' })).toBeVisible()

	await page.keyboard.press('Tab')
	await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
	await page.keyboard.press('Tab')
	await expect(page.getByRole('radio', { name: /Internet and Wi-Fi/ })).toBeFocused()
	await page.keyboard.press('Space')
	await expect(page.getByRole('radio', { name: /Internet and Wi-Fi/ })).toBeChecked()

	await page.getByRole('button', { name: 'Call Support' }).click()
	await expect(page.getByRole('link', { name: /^Call \+/ })).toHaveAttribute('href', /^tel:\+/)
	await expect(page.getByText(/Expires/)).toBeVisible()

	await page.getByLabel('What happened?').fill('Internet is down before my work call. I already rebooted.')
	await page.getByRole('button', { name: 'Send report' }).click()
	await expect(page.getByText(/FRITZ!Box 5590 Fiber/)).toBeVisible()
	await expect(page.getByText('Guest Communication', { exact: true })).toBeVisible()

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
	await page.setViewportSize({ width: 1280, height: 900 })
	expect(await page.locator('body').evaluate((body) => body.scrollWidth)).toBeLessThanOrEqual(1280)
	expect(errors).toEqual([])
})

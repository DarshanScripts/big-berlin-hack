import { expect, test } from '@playwright/test'

test.use({ viewport: { width: 1280, height: 900 } })

test('AI suggested actions approve, edit, dismiss and live update highlights on isolated case', async ({ page }) => {
	const errors: string[] = []
	page.on('pageerror', error => errors.push(error.message))

	await page.goto('/help')
	await page.getByRole('link', { name: 'Report an issue' }).click()
	await page.getByLabel('Issue type').selectOption('internet')
	await page.getByLabel('What happened?').fill('Wi-Fi keeps cutting out on our FRITZ!Box router before an evening presentation.')
	await page.getByRole('button', { name: 'Send report' }).click()
	await expect(page.getByText(/FRITZ!Box 5590 Fiber/)).toBeVisible()

	await page.goto('/ops/queue')
	await page.getByRole('link', { name: /Connectivity check|Internet connectivity/ }).first().click()
	await expect(page.getByRole('heading', { name: 'Case workspace' })).toBeVisible()

	const proposalsCard = page.locator('#ai-actions')
	await expect(proposalsCard.getByRole('heading', { name: 'AI suggested actions' })).toBeVisible()
	await expect(proposalsCard.getByText('Requires staff approval')).toBeVisible()

	const updateItem = proposalsCard.locator('.proposal-item').filter({ hasText: 'Send connectivity update to guest' })
	await updateItem.getByRole('button', { name: 'Edit' }).click()
	await updateItem.getByLabel('Message to guest').fill('We verified your FRITZ!Box line and will recheck stability in 30 minutes.')
	await updateItem.getByRole('button', { name: 'Save & Approve' }).click()
	await expect(updateItem.getByText('Approved · Executed')).toBeVisible()
	await expect(page.locator('#guest-conversation').getByText(/recheck stability in 30 minutes/)).toBeVisible()
	await expect(page.locator('#guest-conversation')).toHaveClass(/live-updated/)
	await expect(page.locator('.live-activity-bar').getByRole('link', { name: /Jump to update/ })).toBeVisible()

	const followupItem = proposalsCard.locator('.proposal-item').filter({ hasText: 'Schedule 60-minute stability check' })
	await followupItem.getByRole('button', { name: 'No · Dismiss' }).click()
	await expect(followupItem).toHaveCount(0)
	await proposalsCard.getByRole('button', { name: 'Restore dismissed (1)' }).click()
	await expect(followupItem).toBeVisible()
	await followupItem.getByRole('button', { name: 'Yes · Approve' }).click()
	await expect(followupItem.getByText('Approved · Executed')).toBeVisible()
	await expect(page.locator('#case-followup')).toHaveClass(/live-updated/)

	expect(await page.locator('body').evaluate(body => body.scrollWidth)).toBeLessThanOrEqual(1280)
	await page.setViewportSize({ width: 390, height: 844 })
	expect(await page.locator('body').evaluate(body => body.scrollWidth)).toBeLessThanOrEqual(390)
	expect(errors).toEqual([])
})

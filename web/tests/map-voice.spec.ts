import { expect, test } from '@playwright/test'

test.use({ viewport: { width: 1280, height: 900 } })

test('map voice panel streams both speakers and gates post-call actions', async ({ page, request }) => {
	const errors: string[] = []
	page.on('pageerror', error => errors.push(error.message))
	try {
		await page.goto('/map')
		const voice = page.getByRole('region', { name: 'Voice agent' })
		await expect(page.getByRole('heading', { name: 'Portfolio Map' })).toBeVisible()
		await expect(voice.getByText('Lukas Weber', { exact: false }).first()).toBeVisible()
		const consent = voice.getByRole('checkbox', { name: /Allow live assistance/ })
		await consent.focus()
		await page.keyboard.press('Space')
		await expect(consent).toBeChecked()
		await page.keyboard.press('Tab')
		await expect(voice.getByRole('button', { name: 'Accept Call' })).toBeFocused()
		await page.keyboard.press('Enter')
		await expect(voice.getByText('Ringing staff phone').first()).toBeVisible()
		await expect(voice.locator('.voice-listening-pill')).toBeVisible()
		await expect(voice.locator('.voice-listening-pill')).toContainText('Listening')
		const feed = voice.getByRole('log', { name: 'Live conversation' })
		await expect(feed.getByText('Is the heating repair still open?')).toBeVisible()
		await expect(feed.getByText('Is the heating', { exact: true })).toHaveCount(0)
		await expect(feed.getByText('I will check the repair record and confirm the next visit.')).toBeVisible()
		await expect(feed.getByText('Private suggestion')).toBeVisible()
		const citation = feed.getByRole('button', { name: 'Open Repair source trail' })
		await citation.click()
		const sourceDialog = page.getByRole('dialog', { name: 'Repair source trail' })
		await expect(sourceDialog.getByText('S01 prior repair').first()).toBeVisible()
		await expect(sourceDialog.getByText(/technician reset the heating system/)).toBeVisible()
		await sourceDialog.getByRole('button', { name: 'Close' }).click()
		await expect(citation).toBeFocused()

		await voice.locator('input[type=file]').setInputFiles({
			name: 'repair-note.txt', mimeType: 'text/plain', buffer: Buffer.from('Boiler repair note'),
		})
		await voice.getByRole('textbox', { name: 'Ask staff copilot' }).fill('What happened after the prior repair?')
		const sent = page.waitForRequest('**/api/ops/agent/chat')
		await voice.getByRole('button', { name: 'Send to staff copilot' }).click()
		expect((await sent).postDataJSON()).toMatchObject({ attachments: [{ name: 'repair-note.txt', mimeType: 'text/plain' }] })
		await expect(feed.getByText('Staff copilot', { exact: true })).toBeVisible()
		await expect(feed.getByText(/replacement quote/i).last()).toBeVisible()

		expect((await request.post('/api/internal/voice/fixture/finish')).status()).toBe(204)
		const proposals = voice.getByRole('region', { name: 'AI suggested actions' })
		await expect(proposals).toBeVisible()
		const outbound = proposals.locator('.proposal-item').filter({ hasText: 'Send guest recap in portal' })
		await expect(outbound).toBeVisible()
		await outbound.getByRole('button', { name: 'Yes · Approve' }).click()
		await expect(outbound.getByText('Approved · Executed')).toBeVisible()
		await expect(voice.getByText(/Outreach \(\d+\)/)).toBeVisible()

		await proposals.getByRole('textbox', { name: 'Ask for a case action' }).fill('Delete Heating repair because it was entered twice.')
		await proposals.getByRole('button', { name: 'Draft action' }).click()
		const removal = proposals.locator('.proposal-item').filter({ hasText: 'Delete Heating repair' })
		await expect(removal).toBeVisible()
		await expect(voice.getByText('Tickets (1)')).toBeVisible()
		await removal.getByRole('button', { name: 'Approve deletion' }).click()
		await expect(removal.getByText('Approved · Executed')).toBeVisible()
		await expect(voice.getByText('Tickets (1)')).toHaveCount(0)

		await page.setViewportSize({ width: 390, height: 844 })
		await expect(voice.getByRole('button', { name: 'Attach file' })).toBeVisible()
		expect(await page.locator('body').evaluate(body => body.scrollWidth)).toBeLessThanOrEqual(390)
		expect(errors).toEqual([])
	} finally {
		await request.post('/api/internal/voice/fixture/reset')
	}
})

test('a ticket draft from staff chat waits for approval', async ({ page, request }) => {
	const casePath = '/api/ops/cases/case-s01'
	try {
		const before = await (await request.get(casePath)).json()
		await page.route('**/api/ops/agent/chat', route => route.fulfill({
			json: {
				reply: 'Review the ticket draft to approve it.',
				source: 'rag_llm',
				citations: [],
				ticketDraft: {
					caseId: before.caseId, caseVersion: before.version, caseLabel: 'Heating repair · North Studio',
					proposal: {
						proposalId: 'wifi-check', title: 'Create Wi-Fi check', actionType: 'create_work',
						priority: 'medium', rationale: 'Requested by staff.',
						data: { kind: 'Wi-Fi check', scope: 'unit', ownerTeam: 'Guest Communication', dueAt: '2027-01-01T12:00:00Z', blocking: false },
					},
				},
			},
		}))
		await page.goto('/map')
		const voice = page.getByRole('region', { name: 'Voice agent' })
		await expect(voice.getByText('Tickets (1)')).toBeVisible()
		await voice.getByRole('textbox', { name: 'Ask staff copilot' }).fill('Create a Wi-Fi check ticket.')
		await voice.getByRole('button', { name: 'Send to staff copilot' }).click()
		const approval = voice.getByRole('region', { name: 'Ticket approval' })
		await expect(approval.getByText('Heating repair · North Studio')).toBeVisible()
		expect((await (await request.get(casePath)).json()).workItems).toEqual(before.workItems)
		await approval.getByRole('button', { name: 'Yes · Approve' }).click()
		await expect(approval.getByText('Approved · Executed')).toBeVisible()
		expect((await (await request.get(casePath)).json()).workItems).toContainEqual(expect.objectContaining({ kind: 'Wi-Fi check' }))
	} finally {
		await request.post('/api/internal/voice/fixture/reset')
	}
})

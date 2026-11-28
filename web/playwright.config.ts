import { defineConfig } from '@playwright/test'

const port = process.env.PLAYWRIGHT_PORT ?? '4173'
const baseURL = `http://127.0.0.1:${port}`

export default defineConfig({
	testDir: './tests',
	testMatch: '**/*.spec.ts',
	workers: 1,
	use: {
		baseURL,
		launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE },
	},
	webServer: {
		command: `npm run dev -- --mode fixtures --host 127.0.0.1 --port ${port} --strictPort`,
		url: baseURL,
	},
})

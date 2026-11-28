import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fixtureApi } from './fixtures/vite.ts'

export default defineConfig(({ mode }) => ({
	plugins: [react(), ...(mode === 'fixtures' ? [fixtureApi()] : [])],
	server: { proxy: mode === 'fixtures' ? undefined : { '/api': process.env.ARBIO_API_URL ?? 'http://127.0.0.1:8000' } },
}))

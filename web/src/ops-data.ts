import { z } from 'zod'

export const clusters = [
	{ id: 'arrivals', label: 'Arrivals & access', shape: '▲' },
	{ id: 'repairs', label: 'Repairs & utilities', shape: '●' },
	{ id: 'stay', label: 'Stay & guest care', shape: '■' },
	{ id: 'bookings', label: 'Bookings & changes', shape: '×' },
] as const

export const cluster = z.enum(['arrivals', 'repairs', 'stay', 'bookings'])
export const situationRow = z.object({
	id: z.string(), title: z.string(), cluster, units: z.array(z.string()), snapshotAt: z.iso.datetime({ offset: true }),
})
export const situationSchema = situationRow.extend({
	brief: z.string(),
	events: z.array(z.object({
		id: z.string(), kind: z.enum(['message', 'repair', 'reservation']), timestamp: z.iso.datetime({ offset: true }),
		title: z.string(), detail: z.string(),
	})),
})

export type Cluster = z.infer<typeof cluster>

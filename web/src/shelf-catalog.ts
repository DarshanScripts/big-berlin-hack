import type { Vec3 } from './iso-math'

export type HomeKind =
	| 'glassTower'
	| 'microCabin'
	| 'cantileverVilla'
	| 'altbau'
	| 'glassArch'
	| 'canalPavilion'
	| 'steppedPenthouse'
	| 'courtyardCluster'

export interface HomeSignalSpec {
	readonly label: string
	readonly reply: string
	readonly kind: 'routine' | 'escalate'
}

export interface ShelfHomeSpec {
	readonly id: string
	readonly name: string
	readonly city: 'Berlin' | 'Vienna'
	readonly kind: HomeKind
	readonly bay: number
	readonly tier: number
	readonly u: number
	readonly v: number
	readonly w: number
	readonly perch: Vec3
	readonly touchTarget: Vec3
	readonly signalAnchor: Vec3
	readonly signals: readonly HomeSignalSpec[]
}

export type HomeActivityState = 'idle' | 'signaling' | 'working' | 'resolved' | 'escalated'

export const BAY_W = 2.35
export const SHELF_D = 1.02
export const TIER_H = 1.13
export const SHELF_T = 0.034
export const TIER_LEVELS = [0.14, 0.14 + TIER_H, 0.14 + TIER_H * 2, 0.14 + TIER_H * 3] as const

const W1 = TIER_LEVELS[1] + SHELF_T
const W2 = TIER_LEVELS[2] + SHELF_T
const W3 = TIER_LEVELS[3] + SHELF_T

export const SHELF_HOMES: readonly ShelfHomeSpec[] = [
	{
		id: 'cantilever',
		name: 'Grunewald Cantilever',
		city: 'Berlin',
		kind: 'cantileverVilla',
		bay: 0,
		tier: 3,
		u: 0.24,
		v: 0.15,
		w: W3,
		perch: { u: 1.44, v: 0.42, w: W3 + 0.36 },
		touchTarget: { u: 1.24, v: 0.42, w: W3 + 0.36 },
		signalAnchor: { u: 1.44, v: 0.42, w: W3 + 0.56 },
		signals: [
			{ label: 'Smart lock PIN', reply: 'PIN resent', kind: 'routine' },
			{ label: 'Early check-in', reply: '13:00 confirmed', kind: 'routine' },
			{ label: 'Wi-Fi details', reply: 'Sent', kind: 'routine' },
		],
	},
	{
		id: 'altbau',
		name: 'Lindenhof Altbau',
		city: 'Berlin',
		kind: 'altbau',
		bay: 0,
		tier: 2,
		u: 0.28,
		v: 0.16,
		w: W2,
		perch: { u: 0.48, v: 0.32, w: W2 + 0.17 },
		touchTarget: { u: 0.72, v: 0.32, w: W2 + 0.17 },
		signalAnchor: { u: 1.15, v: 0.42, w: W2 + 0.56 },
		signals: [
			{ label: 'Wi-Fi guide', reply: 'Guide sent', kind: 'routine' },
			{ label: 'Extra towels', reply: 'Scheduled', kind: 'routine' },
			{ label: 'Boiler F.28', reply: 'Escalated', kind: 'escalate' },
		],
	},
	{
		id: 'canal',
		name: 'Kanalblick Pavilion',
		city: 'Berlin',
		kind: 'canalPavilion',
		bay: 0,
		tier: 1,
		u: 0.16,
		v: 0.15,
		w: W1,
		perch: { u: 1.22, v: 0.48, w: W1 + 0.24 },
		touchTarget: { u: 1.02, v: 0.48, w: W1 + 0.24 },
		signalAnchor: { u: 1.22, v: 0.48, w: W1 + 0.44 },
		signals: [
			{ label: 'Entry code', reply: 'Updated', kind: 'routine' },
			{ label: 'Late checkout', reply: '12:00 set', kind: 'routine' },
			{ label: 'Parking map', reply: 'Shared', kind: 'routine' },
		],
	},
	{
		id: 'microCabin',
		name: 'Spree Micro Cabin',
		city: 'Berlin',
		kind: 'microCabin',
		bay: 1,
		tier: 3,
		u: BAY_W + 0.72,
		v: 0.28,
		w: W3,
		perch: { u: BAY_W + 0.9, v: 0.4, w: W3 + 0.032 },
		touchTarget: { u: BAY_W + 1.1, v: 0.4, w: W3 + 0.12 },
		signalAnchor: { u: BAY_W + 1.16, v: 0.42, w: W3 + 0.35 },
		signals: [
			{ label: 'Keybox PIN', reply: 'Verified', kind: 'routine' },
			{ label: 'Bike locker', reply: 'Unlocked', kind: 'routine' },
			{ label: 'Invoice PDF', reply: 'Sent', kind: 'routine' },
		],
	},
	{
		id: 'glassArch',
		name: 'Atrium Glass Loft',
		city: 'Berlin',
		kind: 'glassArch',
		bay: 1,
		tier: 1,
		u: BAY_W + 0.26,
		v: 0.16,
		w: W1,
		perch: { u: BAY_W + 0.56, v: 0.34, w: W1 + 0.22 },
		touchTarget: { u: BAY_W + 0.88, v: 0.34, w: W1 + 0.22 },
		signalAnchor: { u: BAY_W + 1.16, v: 0.42, w: W1 + 0.46 },
		signals: [
			{ label: 'Check-in guide', reply: 'Delivered', kind: 'routine' },
			{ label: 'Quiet hours', reply: 'Shared', kind: 'routine' },
			{ label: 'Date overlap', reply: 'Escalated', kind: 'escalate' },
		],
	},
	{
		id: 'glassTower',
		name: 'Belvedere Glass Tower',
		city: 'Vienna',
		kind: 'glassTower',
		bay: 2,
		tier: 3,
		u: BAY_W * 2 + 0.44,
		v: 0.16,
		w: W3,
		perch: { u: BAY_W * 2 + 1.02, v: 0.46, w: W3 + 0.6 },
		touchTarget: { u: BAY_W * 2 + 0.88, v: 0.46, w: W3 + 0.6 },
		signalAnchor: { u: BAY_W * 2 + 1.02, v: 0.46, w: W3 + 0.78 },
		signals: [
			{ label: 'Penthouse PIN', reply: 'Code sent', kind: 'routine' },
			{ label: 'Airport taxi', reply: 'Booked', kind: 'routine' },
			{ label: 'AC control', reply: 'Tip sent', kind: 'routine' },
		],
	},
	{
		id: 'steppedPenthouse',
		name: 'Hofgarten Terraces',
		city: 'Vienna',
		kind: 'steppedPenthouse',
		bay: 2,
		tier: 2,
		u: BAY_W * 2 + 0.22,
		v: 0.16,
		w: W2,
		perch: { u: BAY_W * 2 + 0.74, v: 0.42, w: W2 + 0.27 },
		touchTarget: { u: BAY_W * 2 + 1.04, v: 0.42, w: W2 + 0.27 },
		signalAnchor: { u: BAY_W * 2 + 1.14, v: 0.44, w: W2 + 0.5 },
		signals: [
			{ label: 'Trash & keys', reply: 'Steps sent', kind: 'routine' },
			{ label: 'Baby crib', reply: 'Scheduled', kind: 'routine' },
			{ label: 'Laundry code', reply: 'Shared', kind: 'routine' },
		],
	},
	{
		id: 'courtyardCluster',
		name: 'Stadtbahn Studios',
		city: 'Vienna',
		kind: 'courtyardCluster',
		bay: 2,
		tier: 1,
		u: BAY_W * 2 + 0.24,
		v: 0.16,
		w: W1,
		perch: { u: BAY_W * 2 + 1.06, v: 0.36, w: W1 + 0.045 },
		touchTarget: { u: BAY_W * 2 + 1.24, v: 0.42, w: W1 + 0.12 },
		signalAnchor: { u: BAY_W * 2 + 1.16, v: 0.44, w: W1 + 0.38 },
		signals: [
			{ label: 'Luggage drop', reply: 'Locker open', kind: 'routine' },
			{ label: 'Extra pillows', reply: 'Added', kind: 'routine' },
			{ label: 'Checkout 11:00', reply: 'Confirmed', kind: 'routine' },
		],
	},
	{
		id: 'gardenCabin',
		name: 'Prater Garden Cabin',
		city: 'Vienna',
		kind: 'microCabin',
		bay: 1,
		tier: 2,
		u: BAY_W + 0.62,
		v: 0.25,
		w: W2,
		perch: { u: BAY_W + 0.84, v: 0.38, w: W2 + 0.032 },
		touchTarget: { u: BAY_W + 1.03, v: 0.38, w: W2 + 0.12 },
		signalAnchor: { u: BAY_W + 1.13, v: 0.42, w: W2 + 0.38 },
		signals: [
			{ label: 'Garden gate', reply: 'Guide sent', kind: 'routine' },
			{ label: 'Heating timer', reply: 'Steps sent', kind: 'routine' },
		],
	},
]

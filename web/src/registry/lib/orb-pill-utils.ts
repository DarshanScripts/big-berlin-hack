'use client';

import { useEffect, useState } from 'react';
import type { OrbState } from './orb-state';

export type OrbMessages = Partial<Record<OrbState, string | readonly string[]>>;

export const DEFAULT_ORB_MESSAGES: Record<OrbState, string> = {
  idle: 'Ready',
  connecting: 'Connecting',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
  error: 'Something went wrong',
  disabled: 'Unavailable',
};

const SHIMMER_STATES: readonly OrbState[] = ['connecting', 'thinking'];

const messageList = (state: OrbState, messages?: OrbMessages): readonly string[] => {
  const custom = messages?.[state];
  if (typeof custom === 'string') return [custom];
  if (custom && custom.length > 0) return custom;
  return [DEFAULT_ORB_MESSAGES[state]];
};

const useRotatingMessage = (list: readonly string[], interval: number): string => {
  const key = list.join('\u0000');
  const [tick, setTick] = useState({ key, index: 0 });
  const index = tick.key === key ? tick.index : 0;

  useEffect(() => {
    if (list.length < 2) return;
    const id = window.setInterval(
      () => setTick((prev) => ({ key, index: prev.key === key ? (prev.index + 1) % list.length : 1 })),
      interval,
    );
    return () => window.clearInterval(id);
  }, [key, list.length, interval]);

  return list[index % list.length];
};

export const useOrbMessage = (
  state: OrbState,
  { text, messages, interval = 2600 }: { text?: string; messages?: OrbMessages; interval?: number } = {},
): string => {
  const rotating = useRotatingMessage(messageList(state, messages), interval);
  return text ?? rotating;
};

export const isShimmerState = (state: OrbState): boolean => SHIMMER_STATES.includes(state);

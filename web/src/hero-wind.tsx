import { useEffect, useRef, useState } from 'react'

export type SceneMotionMode = 'foliage' | 'water-mist' | 'pool-scrub'

const MODE_INDEX: Record<SceneMotionMode, number> = {
	foliage: 0,
	'water-mist': 1,
	'pool-scrub': 2,
}

const IMAGE_ASPECT = 16 / 9

const VERTEX_SHADER = `
attribute vec2 a_pos;
varying vec2 v_uv;
void main() {
	v_uv = vec2(a_pos.x * 0.5 + 0.5, 0.5 - a_pos.y * 0.5);
	gl_Position = vec4(a_pos, 0.0, 1.0);
}
`

const FRAGMENT_SHADER = `
precision mediump float;

uniform sampler2D u_scene;
uniform sampler2D u_mask;
uniform float u_time;
uniform float u_mode;
uniform vec2 u_resolution;

varying vec2 v_uv;

float hash1(float n) {
	return fract(sin(n * 127.1 + 311.7) * 43758.5453123);
}

float hash2(vec2 p) {
	return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
}

float noise1(float x) {
	float i = floor(x);
	float f = fract(x);
	float u = f * f * (3.0 - 2.0 * f);
	return mix(hash1(i), hash1(i + 1.0), u);
}

float noise2(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	vec2 u = f * f * (3.0 - 2.0 * f);
	float a = hash2(i);
	float b = hash2(i + vec2(1.0, 0.0));
	float c = hash2(i + vec2(0.0, 1.0));
	float d = hash2(i + vec2(1.0, 1.0));
	return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float gentleBreeze(float t, float x) {
	float travel = t - x * 1.35;
	float slow = noise1(travel * 0.19 + 2.3);
	float med = noise1(travel * 0.49 + 11.7);
	float puff = noise1(travel * 1.18 + 27.4);
	float blend = slow * 0.56 + med * 0.30 + puff * 0.14;
	float surge = smoothstep(0.40, 0.88, blend);
	float whisper = 0.10 + 0.06 * noise1(t * 0.33 + x * 2.5);
	return whisper + surge * 0.90;
}

void main() {
	float viewAspect = u_resolution.x / max(u_resolution.y, 1.0);
	vec2 uv = v_uv;
	if (viewAspect > ${IMAGE_ASPECT.toFixed(6)}) {
		float scaleY = ${IMAGE_ASPECT.toFixed(6)} / viewAspect;
		uv.y = 1.0 - (1.0 - v_uv.y) * scaleY;
	} else {
		float scaleX = viewAspect / ${IMAGE_ASPECT.toFixed(6)};
		uv.x = 0.5 + (v_uv.x - 0.5) * scaleX;
	}

	vec4 baseColor = texture2D(u_scene, uv);
	vec3 mask = texture2D(u_mask, uv).rgb;

	if (mask.r < 0.005 && mask.g < 0.005) {
		gl_FragColor = baseColor;
		return;
	}

	float wind = gentleBreeze(u_time, uv.x);
	vec2 offset = vec2(0.0);

	if (u_mode < 0.5) {
		float cluster = noise2(vec2(uv.x * 18.0 - u_time * 0.32, uv.y * 16.0)) * 6.28318;
		float branchN = noise2(vec2(uv.x * 32.0 - u_time * 0.85, uv.y * 28.0 + u_time * 0.28)) - 0.5;
		float leaf1 = noise2(vec2(uv.x * 110.0 - u_time * 3.4, uv.y * 92.0 + u_time * 1.6)) - 0.5;
		float leaf2 = noise2(vec2(uv.x * 180.0 + u_time * 5.1, uv.y * 155.0 - u_time * 3.3)) - 0.5;

		float canopyX = (sin(u_time * 1.15 + cluster) * 0.00075 + branchN * 0.00105 + leaf1 * 0.00115 + leaf2 * 0.00065) * wind;
		float canopyY = (branchN * 0.00055 + (leaf1 - leaf2) * 0.00065) * wind;

		float grassWave = noise2(vec2(uv.x * 20.0 - u_time * 1.15, uv.y * 10.0)) - 0.45;
		float grassFine = noise2(vec2(uv.x * 92.0 - u_time * 3.8, uv.y * 38.0)) - 0.5;
		float grassX = (grassWave * 0.0024 + grassFine * 0.00095) * wind;
		float grassY = abs(grassX) * 0.22;

		offset = vec2(canopyX * mask.r + grassX * mask.g, canopyY * mask.r + grassY * mask.g);
	} else if (u_mode < 1.5) {
		float depth = smoothstep(0.72, 0.98, uv.y);
		float r1 = sin(uv.y * 145.0 - u_time * 1.55 + uv.x * 22.0);
		float r2 = noise2(vec2(uv.x * 32.0 - u_time * 0.55, uv.y * 95.0 - u_time * 0.95)) - 0.5;
		float waterX = (r1 * 0.00055 + r2 * 0.00145) * (0.45 + 0.55 * depth) * (0.65 + 0.35 * wind);
		float waterY = (r2 * 0.00045) * (0.45 + 0.55 * depth);

		float mistDrift = noise2(vec2(uv.x * 16.0 - u_time * 0.9, uv.y * 28.0)) - 0.5;
		float mistX = mistDrift * 0.0024;
		float mistY = (noise2(vec2(uv.x * 22.0 - u_time * 0.6, uv.y * 34.0)) - 0.5) * 0.0007;

		offset = vec2(waterX * mask.r + mistX * mask.g, waterY * mask.r + mistY * mask.g);
	} else {
		float depth = smoothstep(0.64, 0.98, uv.y);
		float p1 = sin(uv.y * 125.0 - u_time * 1.25 + uv.x * 16.0);
		float p2 = noise2(vec2(uv.x * 26.0 - u_time * 0.42, uv.y * 82.0 - u_time * 0.72)) - 0.5;
		float poolX = (p1 * 0.00045 + p2 * 0.00135) * (0.4 + 0.6 * depth) * (0.65 + 0.35 * wind);
		float poolY = p2 * 0.00042 * (0.4 + 0.6 * depth);

		float scrubN = noise2(vec2(uv.x * 78.0 - u_time * 2.4, uv.y * 64.0 + u_time * 1.1)) - 0.5;
		float scrubX = scrubN * 0.0012 * wind;
		float scrubY = scrubN * 0.00045 * wind;

		offset = vec2(poolX * mask.r + scrubX * mask.g, poolY * mask.r + scrubY * mask.g);
	}

	vec2 sampleUv = clamp(uv - offset, vec2(0.001), vec2(0.999));
	vec4 displaced = texture2D(u_scene, sampleUv);

	if (u_mode < 0.5) {
		float srcLuma = dot(displaced.rgb, vec3(0.299, 0.587, 0.114));
		float srcRed = displaced.r - max(displaced.g, displaced.b);
		float isStone = smoothstep(0.62, 0.78, srcLuma) * (1.0 - smoothstep(0.05, 0.14, srcRed));
		gl_FragColor = vec4(mix(displaced.rgb, baseColor.rgb, isStone), 1.0);
		return;
	}

	vec3 srcMask = texture2D(u_mask, sampleUv).rgb;
	float edgeKeep = clamp((srcMask.r + srcMask.g) * 2.5, 0.0, 1.0);
	gl_FragColor = vec4(mix(baseColor.rgb, displaced.rgb, edgeKeep), 1.0);
}
`

function compileShader(gl: WebGLRenderingContext, type: number, source: string): WebGLShader | null {
	const shader = gl.createShader(type)
	if (!shader) return null
	gl.shaderSource(shader, source)
	gl.compileShader(shader)
	if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
		gl.deleteShader(shader)
		return null
	}
	return shader
}

function createTexture(gl: WebGLRenderingContext, image: HTMLImageElement): WebGLTexture | null {
	const texture = gl.createTexture()
	if (!texture) return null
	gl.bindTexture(gl.TEXTURE_2D, texture)
	gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
	gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
	gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
	gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
	gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image)
	return texture
}

function loadImage(src: string): Promise<HTMLImageElement> {
	return new Promise((resolve, reject) => {
		const img = new Image()
		img.decoding = 'async'
		img.onload = () => resolve(img)
		img.onerror = () => reject(new Error(`Failed to load ${src}`))
		img.src = src
	})
}

export function HeroWindCanvas({
	imageSrc,
	maskSrc,
	mode,
}: {
	imageSrc: string
	maskSrc: string
	mode: SceneMotionMode
}) {
	const canvasRef = useRef<HTMLCanvasElement>(null)
	const [ready, setReady] = useState(false)

	useEffect(() => {
		const canvas = canvasRef.current
		if (!canvas) return
		const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
		if (reducedMotion.matches) return

		const gl = canvas.getContext('webgl', { alpha: false, antialias: false, powerPreference: 'low-power' })
		if (!gl) return

		let disposed = false
		let rafId = 0
		let program: WebGLProgram | null = null
		let vertexShader: WebGLShader | null = null
		let fragmentShader: WebGLShader | null = null
		let buffer: WebGLBuffer | null = null
		let sceneTexture: WebGLTexture | null = null
		let maskTexture: WebGLTexture | null = null
		let resizeObserver: ResizeObserver | null = null

		const resize = () => {
			const rect = canvas.getBoundingClientRect()
			const dpr = Math.min(window.devicePixelRatio || 1, 2)
			const width = Math.max(1, Math.round(rect.width * dpr))
			const height = Math.max(1, Math.round(rect.height * dpr))
			if (canvas.width !== width || canvas.height !== height) {
				canvas.width = width
				canvas.height = height
			}
			gl.viewport(0, 0, canvas.width, canvas.height)
		}

		const stop = () => {
			if (rafId) {
				cancelAnimationFrame(rafId)
				rafId = 0
			}
		}

		const onMotionChange = (event: MediaQueryListEvent) => {
			if (event.matches) {
				stop()
				setReady(false)
			}
		}
		reducedMotion.addEventListener('change', onMotionChange)

		Promise.all([loadImage(imageSrc), loadImage(maskSrc)])
			.then(([sceneImg, maskImg]) => {
				if (disposed) return
				vertexShader = compileShader(gl, gl.VERTEX_SHADER, VERTEX_SHADER)
				fragmentShader = compileShader(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER)
				if (!vertexShader || !fragmentShader) return

				program = gl.createProgram()
				if (!program) return
				gl.attachShader(program, vertexShader)
				gl.attachShader(program, fragmentShader)
				gl.linkProgram(program)
				if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return

				buffer = gl.createBuffer()
				if (!buffer) return
				gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
				gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW)

				sceneTexture = createTexture(gl, sceneImg)
				maskTexture = createTexture(gl, maskImg)
				if (!sceneTexture || !maskTexture) return

				const posLoc = gl.getAttribLocation(program, 'a_pos')
				const sceneLoc = gl.getUniformLocation(program, 'u_scene')
				const maskLoc = gl.getUniformLocation(program, 'u_mask')
				const timeLoc = gl.getUniformLocation(program, 'u_time')
				const modeLoc = gl.getUniformLocation(program, 'u_mode')
				const resLoc = gl.getUniformLocation(program, 'u_resolution')
				if (posLoc < 0 || !sceneLoc || !maskLoc || !timeLoc || !modeLoc || !resLoc) return

				gl.useProgram(program)
				gl.enableVertexAttribArray(posLoc)
				gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0)
				gl.activeTexture(gl.TEXTURE0)
				gl.bindTexture(gl.TEXTURE_2D, sceneTexture)
				gl.uniform1i(sceneLoc, 0)
				gl.activeTexture(gl.TEXTURE1)
				gl.bindTexture(gl.TEXTURE_2D, maskTexture)
				gl.uniform1i(maskLoc, 1)
				gl.uniform1f(modeLoc, MODE_INDEX[mode])

				resize()
				resizeObserver = new ResizeObserver(resize)
				resizeObserver.observe(canvas)

				const startTime = performance.now()
				const render = (now: number) => {
					if (disposed || reducedMotion.matches) return
					if (!document.hidden) {
						gl.uniform1f(timeLoc, (now - startTime) * 0.001)
						gl.uniform2f(resLoc, canvas.width, canvas.height)
						gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4)
					}
					rafId = requestAnimationFrame(render)
				}

				gl.uniform1f(timeLoc, 0)
				gl.uniform2f(resLoc, canvas.width, canvas.height)
				gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4)
				setReady(true)
				rafId = requestAnimationFrame(render)
			})
			.catch(() => {})

		return () => {
			disposed = true
			stop()
			reducedMotion.removeEventListener('change', onMotionChange)
			resizeObserver?.disconnect()
			if (sceneTexture) gl.deleteTexture(sceneTexture)
			if (maskTexture) gl.deleteTexture(maskTexture)
			if (buffer) gl.deleteBuffer(buffer)
			if (program) gl.deleteProgram(program)
			if (vertexShader) gl.deleteShader(vertexShader)
			if (fragmentShader) gl.deleteShader(fragmentShader)
		}
	}, [imageSrc, maskSrc, mode])

	return (
		<canvas
			ref={canvasRef}
			className={ready ? 'home-hero-canvas home-hero-canvas-ready' : 'home-hero-canvas'}
			aria-hidden="true"
		/>
	)
}

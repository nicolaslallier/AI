import { afterEach, describe, expect, it, vi } from 'vitest'
import { demanderMusique, lireTheme, changerTheme } from './api'

afterEach(() => vi.unstubAllGlobals())

describe('demanderMusique', () => {
  it('envoie le texte et le context_id, renvoie la réponse', async () => {
    const f = vi.fn(async () => new Response(JSON.stringify({ texte: 'ok', context_id: 'c2' })))
    vi.stubGlobal('fetch', f)
    expect(await demanderMusique('salut', 'c1')).toEqual({ texte: 'ok', context_id: 'c2' })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/musique')
    expect(JSON.parse(init.body as string)).toEqual({ texte: 'salut', context_id: 'c1' })
  })

  it('remonte le détail du 502', async () => {
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ detail: 'injoignable' }), { status: 502 }))
    await expect(demanderMusique('x', null)).rejects.toThrow('injoignable')
  })
})

describe('lireTheme', () => {
  it('appelle GET /api/theme et renvoie ThemeActuel', async () => {
    const reponse = { nom: 'clair', couleur: '#fff' }
    const f = vi.fn(async () => new Response(JSON.stringify(reponse)))
    vi.stubGlobal('fetch', f)
    expect(await lireTheme()).toEqual(reponse)
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/theme')
    expect(init.method).toBe('GET')
  })

  it('remonte le détail du 502', async () => {
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ detail: 'injoignable' }), { status: 502 }))
    await expect(lireTheme()).rejects.toThrow('injoignable')
  })
})

describe('changerTheme', () => {
  it('appelle PUT /api/theme avec body {nom: "sombre"}', async () => {
    const f = vi.fn(async () => new Response(JSON.stringify({ nom: 'sombre' })))
    vi.stubGlobal('fetch', f)
    expect(await changerTheme('sombre')).toEqual({ nom: 'sombre' })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/theme')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body as string)).toEqual({ nom: 'sombre' })
  })

  it('appelle PUT /api/theme avec body {nom: "clair"}', async () => {
    const f = vi.fn(async () => new Response(JSON.stringify({ nom: 'clair' })))
    vi.stubGlobal('fetch', f)
    expect(await changerTheme('clair')).toEqual({ nom: 'clair' })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/theme')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body as string)).toEqual({ nom: 'clair' })
  })

  it('remonte le détail du 502', async () => {
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ detail: 'injoignable' }), { status: 502 }))
    await expect(changerTheme('sombre')).rejects.toThrow('injoignable')
  })
})

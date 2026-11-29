import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, nextTick, type App } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { ThemeActuel } from '../api'
import ReglagesView from './ReglagesView.vue'

vi.mock('../api', () => ({
  lireTheme: vi.fn(),
  changerTheme: vi.fn(),
}))
import { lireTheme, changerTheme } from '../api'

let app: App
let racine: HTMLElement

const themes = [
  { nom: 'clair', couleur: '#ffffff', label: 'Clair' },
  { nom: 'sombre', couleur: '#1a1a2e', label: 'Sombre' },
  { nom: 'high-contrast', couleur: '#000000', label: 'High contrast' },
  { nom: 'ocean', couleur: '#006994', label: 'Océan' },
] as const

async function monter(themeCourant?: ThemeActuel) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<i/>' } }] })
  racine = document.createElement('div')
  document.body.append(racine)
  app = createApp(ReglagesView).use(router)
  app.mount(racine)
  await nextTick()
}

beforeEach(() => {
  vi.mocked(lireTheme).mockReset()
  vi.mocked(changerTheme).mockReset()
})

afterEach(() => {
  app.unmount()
  racine.remove()
})

it('affiche exactement 4 cartes de thèmes', async () => {
  vi.mocked(lireTheme).mockResolvedValue({ nom: 'clair', couleur: '#fff' })
  await monter()
  const cartes = racine.querySelectorAll('.carte')
  expect(cartes).toHaveLength(4)
})

it('le thème actif porte un badge "Actif"', async () => {
  vi.mocked(lireTheme).mockResolvedValue({ nom: 'sombre', couleur: '#1a1a2e' })
  await monter()
  const badges = [...racine.querySelectorAll('.carte')].map((c) => c.querySelector('.badge'))
  const badgesActifs = badges.filter((b) => b !== null && b.textContent?.trim() === 'Actif')
  expect(badgesActifs).toHaveLength(1)
  // Le thème sombre est actif, pas les autres
  const carteSombre = [...racine.querySelectorAll('.carte')].find((c) => c.querySelector('h2')?.textContent?.includes('Sombre'))
  expect(carteSombre?.querySelector('.badge')?.textContent?.trim()).toBe('Actif')
  const carteClair = [...racine.querySelectorAll('.carte')].find((c) => c.querySelector('h2')?.textContent?.includes('Clair'))
  expect(carteClair?.querySelector('.badge')).toBeNull()
})

it('cliquer sur "Appliquer" appelle changerTheme(nom) et met à jour le badge', async () => {
  vi.mocked(lireTheme).mockResolvedValue({ nom: 'clair', couleur: '#fff' })
  vi.mocked(changerTheme).mockResolvedValue({ nom: 'ocean', couleur: '#006994' })
  await monter()

  const boutons = [...racine.querySelectorAll('button')].filter((b) => b.textContent?.trim() === 'Appliquer')
  expect(boutons).toHaveLength(4)

  // Cliquer sur le bouton de la carte "Océan"
  const carteOcean = [...racine.querySelectorAll('.carte')].find((c) => c.querySelector('h2')?.textContent?.includes('Océan'))
  const boutonOcean = carteOcean!.querySelector('button') as HTMLButtonElement
  const promesse = boutonOcean.click()
  await nextTick()
  await promesse
  await nextTick()

  expect(changerTheme).toHaveBeenCalledWith('ocean')
  // Le badge "Actif" devrait maintenant être sur Océan
  const nouveauBadge = carteOcean!.querySelector('.badge')
  expect(nouveauBadge?.textContent?.trim()).toBe('Actif')
  // Le thème clair n'a plus de badge
  const carteClair = [...racine.querySelectorAll('.carte')].find((c) => c.querySelector('h2')?.textContent?.includes('Clair'))
  expect(carteClair?.querySelector('.badge')).toBeNull()
})

it('en cas de 403, un message "Accès non autorisé" s\'affiche', async () => {
  vi.mocked(lireTheme).mockResolvedValue({ nom: 'clair', couleur: '#fff' })
  const erreur403 = new Error('Forbidden') as Error & { status?: number }
  erreur403.status = 403
  vi.mocked(changerTheme).mockRejectedValue(erreur403)
  await monter()

  const carteSombre = [...racine.querySelectorAll('.carte')].find((c) => c.querySelector('h2')?.textContent?.includes('Sombre'))
  const boutonSombre = carteSombre!.querySelector('button') as HTMLButtonElement
  const promesse = boutonSombre.click()
  await nextTick()
  await promesse
  await nextTick()

  expect(racine.querySelector('.erreur')?.textContent).toBe('Accès non autorisé')
})

it('en cas d\'erreur réseau, un message d\'alerte s\'affiche', async () => {
  vi.mocked(lireTheme).mockResolvedValue({ nom: 'clair', couleur: '#fff' })
  const erreurReseau = new Error('injoignable') as Error & { status?: number }
  erreurReseau.status = 502
  vi.mocked(changerTheme).mockRejectedValue(erreurReseau)
  await monter()

  const carteSombre = [...racine.querySelectorAll('.carte')].find((c) => c.querySelector('h2')?.textContent?.includes('Sombre'))
  const boutonSombre = carteSombre!.querySelector('button') as HTMLButtonElement
  const promesse = boutonSombre.click()
  await nextTick()
  await promesse
  await nextTick()

  expect(racine.querySelector('.erreur')?.textContent).toContain('Erreur réseau')
  expect(racine.querySelector('.erreur')?.textContent).toContain('injoignable')
})

it('l\'aperçu de chaque carte utilise la couleur du thème', async () => {
  vi.mocked(lireTheme).mockResolvedValue({ nom: 'clair', couleur: '#fff' })
  await monter()

  const apercus = [...racine.querySelectorAll('.apercu')]
  expect(apercus).toHaveLength(4)

  // Vérifier que les couleurs CSS sont bien appliquées
  const styles = apercus.map((a) => (a as HTMLElement).style.backgroundColor)
  // Les couleurs doivent correspondre aux thèmes définis (le navigateur convertit les hex en rgb)
  expect(styles).toContain('rgb(255, 255, 255)')
  expect(styles).toContain('rgb(26, 26, 46)')
  expect(styles).toContain('rgb(0, 0, 0)')
  expect(styles).toContain('rgb(0, 105, 148)')
})

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { I18nextProvider, initReactI18next } from 'react-i18next'
import i18n from 'i18next'

import enTranslation from '../i18n/locales/en/translation.json'
import { WorkspaceView } from '../views/WorkspaceView'
import { isServerOwnedAdsPath } from '../lib/storeAds'

const i18nTestInstance = i18n.createInstance()
i18nTestInstance.use(initReactI18next).init({
  resources: { en: { translation: enTranslation } },
  lng: 'en',
})

const noop = () => {}

function renderWorkspace(path: string) {
  return render(
    <I18nextProvider i18n={i18nTestInstance}>
      <WorkspaceView
        wsSelectedFile={path}
        wsEditorContent="row\tone"
        wsFileContent="row\tone"
        wsEditorDirty={false}
        wsSaving={false}
        wsShowHistory={false}
        wsFileHistory={[]}
        wsPreviewCommit={null}
        wsPreviewContent=""
        wsFileTooLarge={null}
        wsStructured={null}
        wsStructuredError={false}
        retryLoadStructured={noop}
        setWsEditorContent={noop}
        setWsEditorDirty={noop}
        setWsShowHistory={noop}
        setWsPreviewCommit={noop}
        loadFileHistory={noop}
        previewVersion={noop}
        resetFileToVersion={noop}
        deleteWsFile={noop}
        saveWsFile={noop}
      />
    </I18nextProvider>,
  )
}

describe('the store ad tables render read-only', () => {
  it('a file under store-data/<slug>/ads/ is read-only', () => {
    renderWorkspace('store-data/acme/ads/notes.txt')
    const editor = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(editor).toHaveAttribute('readonly')
    // The save/delete buttons are the editable surface; both hidden.
    expect(
      screen.queryByRole('button', { name: /save/i }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /delete/i }),
    ).not.toBeInTheDocument()
  })

  it('a sibling outside ads/ stays editable', () => {
    renderWorkspace('store-data/acme/reports/notes.txt')
    const editor = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(editor).not.toHaveAttribute('readonly')
    expect(
      screen.queryByRole('button', { name: /save/i }),
    ).toBeInTheDocument()
  })

  it('the path match mirrors the server rule', () => {
    expect(isServerOwnedAdsPath('store-data/acme/ads/TARGETS.tsv')).toBe(true)
    expect(isServerOwnedAdsPath('./store-data/acme/ads/x.tsv')).toBe(true)
    expect(isServerOwnedAdsPath('Store-Data/acme/ADS/x.tsv')).toBe(true)
    expect(isServerOwnedAdsPath('store-data/acme/reports/x.tsv')).toBe(false)
    expect(isServerOwnedAdsPath('stores/acme/ads/x.tsv')).toBe(false)
    expect(isServerOwnedAdsPath('store-data/ads')).toBe(false)
    expect(isServerOwnedAdsPath(null)).toBe(false)
  })
})

"""Operações GraphQL do Suwayomi-Server (endpoint /api/graphql).

Se o schema mudar numa versão nova, ajuste só aqui. O playground do GraphiQL
fica em http://localhost:4567/api/graphql para conferir os campos.
"""

# Conferido contra o código do Suwayomi-Server (commit 4081b05, nov/2026).
# Versões atuais trocaram "extensionRepos" por "extension stores".
ADD_EXTENSION_STORE = """
mutation($url: String!) {
  addExtensionStore(input: {indexUrl: $url}) {
    extensionStore { name indexUrl }
  }
}
"""

LIST_EXTENSION_STORES = """
query { extensionStores { nodes { name indexUrl } } }
"""

FETCH_EXTENSIONS = """
mutation {
  fetchExtensions(input: {}) {
    extensions { pkgName name lang versionName isInstalled hasUpdate isNsfw }
  }
}
"""

INSTALL_EXTENSION = """
mutation($pkg: String!) {
  updateExtension(input: {id: $pkg, patch: {install: true}}) {
    extension { pkgName name isInstalled }
  }
}
"""

UPDATE_EXTENSION = """
mutation($pkg: String!) {
  updateExtension(input: {id: $pkg, patch: {update: true}}) {
    extension { pkgName name versionName }
  }
}
"""

LIST_SOURCES = """
query {
  sources { nodes { id name lang displayName isNsfw } }
}
"""

SEARCH_SOURCE = """
mutation($source: LongString!, $query: String!, $page: Int!) {
  fetchSourceManga(input: {source: $source, type: SEARCH, query: $query, page: $page}) {
    hasNextPage
    mangas { id title author thumbnailUrl url }
  }
}
"""

FETCH_MANGA = """
mutation($id: Int!) {
  fetchManga(input: {id: $id}) {
    manga { id title author artist description thumbnailUrl status
            source { id displayName lang } }
  }
}
"""

ADD_TO_LIBRARY = """
mutation($id: Int!) {
  updateManga(input: {id: $id, patch: {inLibrary: true}}) { manga { id inLibrary } }
}
"""

FETCH_CHAPTERS = """
mutation($id: Int!) {
  fetchChapters(input: {mangaId: $id}) {
    chapters { id name chapterNumber scanlator sourceOrder uploadDate }
  }
}
"""

FETCH_CHAPTER_PAGES = """
mutation($id: Int!) {
  fetchChapterPages(input: {chapterId: $id}) { pages }
}
"""

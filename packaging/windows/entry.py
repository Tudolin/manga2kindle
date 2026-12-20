"""Ponto de entrada do .exe (PyInstaller)."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from manga2kindle.desktop import main
    main()

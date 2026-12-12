# Ubuntu benennt zwei Rust-Werkzeuge wegen Namenskonflikten um (fd → fdfind, bat → batcat).
# Die üblichen Namen kommen hinten in den PATH, damit ein gleichnamiges Programm Vorrang behält.
case ":$PATH:" in
    *":/usr/lib/frametide/dev-bin:"*) ;;
    *) PATH="$PATH:/usr/lib/frametide/dev-bin"; export PATH ;;
esac

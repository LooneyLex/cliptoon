import sys

# Plain "python -m cliptoon" opens the app window; "--cli" (or any CLI flag) uses the terminal.
args = sys.argv[1:]
if args:
    from .cli import main
    main([a for a in args if a != "--cli"])
else:
    from .gui import main
    main()

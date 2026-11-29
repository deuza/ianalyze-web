"""
ianalyze-web: the collection of IAnalyze, without a terminal.

The package gathers the material for the analysis of a chess game by an
LLM: the PGN, the statistics of the Lichess explorer, the catalog of
openings and the evaluations of Stockfish. It writes an archive and the
analysis prompt, or the short prompt alone. It analyzes nothing itself.

The code comes from ianalyze.py, version 5.0.1 of IAnalyze
(https://github.com/deuza/IAnalyze), cut into modules. What depended on
a terminal is gone: the answers of the player arrive as data
(answers.py), the server settings come from a file (config.py), and the
whole collection is a function (collect.py).
"""

#: Version of the application, following semantic versioning. It is
#: repeated in the user agent header: this is the only place to change.
VERSION = "0.1.0"

#: Address of the project repository, quoted at the top of the analysis
#: prompt so that the analyst, or anyone the prompt is passed on to,
#: knows where the prompt and the archive come from.
REPOSITORY = "https://github.com/deuza/ianalyze-web"

#: User agent header, out of courtesy towards the API.
USER_AGENT = "ianalyze-web/%s (+%s)" % (VERSION, REPOSITORY)

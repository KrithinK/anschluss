import os

os.environ["HISTORY_UPDATE"] = "0"  # tests never download
os.environ["WEATHER"] = "0"  # nor the weather forecast
os.environ["BAHN_DE"] = "0"  # tests never call the live bahn.de API unless they mock it

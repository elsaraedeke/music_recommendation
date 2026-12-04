import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_FILE = BASE_DIR / "data" / "raw" / "spotify_songs.csv"
OUTPUT_DIR = BASE_DIR / "data" / "cleaned_data"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

df = pd.read_csv(RAW_FILE)

print("Source rows:", len(df))
print("Exact duplicate rows:", df.duplicated().sum())
print("Repeated track IDs:", df.duplicated(subset=["track_id"]).sum())
print("Unique tracks:", df["track_id"].nunique())

conflicts = df.groupby("track_id").agg(
    name_count=("track_name", "nunique"),
    artist_count=("track_artist", "nunique"),
    album_count=("track_album_id", "nunique")
)

conflicting_tracks = conflicts[
    (conflicts["name_count"] > 1) |
    (conflicts["artist_count"] > 1) |
    (conflicts["album_count"] > 1)
]

print("Track IDs with conflicting metadata:", len(conflicting_tracks))

release_dates = df["track_album_release_date"].astype(str)

date_formats = {
    "YYYY": release_dates.str.fullmatch(r"\d{4}").sum(),
    "YYYY-MM": release_dates.str.fullmatch(r"\d{4}-\d{2}").sum(),
    "YYYY-MM-DD": release_dates.str.fullmatch(r"\d{4}-\d{2}-\d{2}").sum()
}

recognized = sum(date_formats.values())
print("Unrecognized date formats:", len(df) - recognized)

playlist_conflicts = df.groupby("playlist_id").agg(
    genre_count=("playlist_genre", "nunique"),
    subgenre_count=("playlist_subgenre", "nunique")
)

print(
    "Playlists with multiple genres:",
    (playlist_conflicts["genre_count"] > 1).sum()
)
print(
    "Playlists with multiple subgenres:",
    (playlist_conflicts["subgenre_count"] > 1).sum()
)

clean_df = df.copy()

required_columns = [
    "track_id",
    "track_name",
    "track_artist",
    "track_album_id",
    "track_album_name"
]

clean_df = clean_df.dropna(subset=required_columns).copy()

print("Rows with required fields:", len(clean_df))

text_columns = [
    "track_id",
    "track_name",
    "track_artist",
    "track_album_id",
    "track_album_name",
    "track_album_release_date",
    "playlist_id",
    "playlist_name",
    "playlist_genre",
    "playlist_subgenre"
]

for column in text_columns:
    clean_df[column] = clean_df[column].str.strip()

for column in required_columns:
    clean_df = clean_df[
        clean_df[column].notna() &
        clean_df[column].ne("")
    ].copy()

bounded_columns = [
    "danceability",
    "energy",
    "speechiness",
    "acousticness",
    "instrumentalness",
    "liveness",
    "valence"
]

invalid_numeric = pd.Series(False, index=clean_df.index)

for column in bounded_columns:
    invalid_numeric |= ~clean_df[column].between(0, 1)

invalid_numeric |= ~clean_df["track_popularity"].between(0, 100)
invalid_numeric |= ~clean_df["key"].between(0, 11)
invalid_numeric |= ~clean_df["mode"].isin([0, 1])
invalid_numeric |= clean_df["duration_ms"] <= 0
invalid_numeric |= clean_df["tempo"] < 0

print("Rows with invalid numeric values:", invalid_numeric.sum())

if invalid_numeric.any():
    print(clean_df.loc[invalid_numeric].to_string())
    raise ValueError("Invalid numeric records need review.")

clean_df["release_date_precision"] = (
    clean_df["track_album_release_date"]
    .str.count("-")
    .map({0: "year", 1: "month", 2: "day"})
)

def valid_release_date(value):
    try:
        if len(value) == 4:
            pd.to_datetime(value, format="%Y", errors="raise")
        elif len(value) == 7:
            pd.to_datetime(value, format="%Y-%m", errors="raise")
        elif len(value) == 10:
            pd.to_datetime(value, format="%Y-%m-%d", errors="raise")
        else:
            return False
        return True
    except (ValueError, TypeError):
        return False

invalid_dates = ~clean_df[
    "track_album_release_date"
].apply(valid_release_date)

print("Invalid release dates:", invalid_dates.sum())

if invalid_dates.any():
    raise ValueError("Invalid release dates need review.")

clean_df = clean_df.drop_duplicates()

clean_df.to_csv(
    OUTPUT_DIR / "spotify_cleaned.csv",
    index=False
)

print("Cleaned rows:", len(clean_df))
print("Unique tracks:", clean_df["track_id"].nunique())
print("Saved data/cleaned_data/spotify_cleaned.csv")

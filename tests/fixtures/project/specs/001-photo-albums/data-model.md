# Data Model: Photo Albums

## Album

| Field | Type | Notes |
| ----- | ---- | ----- |
| id | UUID | primary key |
| title | text | unique per owner |
| position | integer | drag-and-drop order |
| owner_id | UUID | FK users.id |

## Photo

| Field | Type | Notes |
| ----- | ---- | ----- |
| id | UUID | primary key |
| album_id | UUID | FK albums.id |
| taken_at | timestamptz | sort key |

Schema changes ship as Alembic migrations.

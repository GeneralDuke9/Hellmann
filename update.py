from __future__ import annotations

import datetime
import os
import smtplib
import ssl
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

import requests

STATIONS_MAPPING = {
    215: "Voorschoten",
    235: "De Kooy",
    240: "Schiphol",
    242: "Vlieland",
    249: "Berkhout",
    251: "Hoorn (Terschelling)",
    257: "Wijk aan Zee",
    260: "De Bilt",
    267: "Stavoren",
    269: "Lelystad",
    270: "Leeuwarden",
    273: "Marknesse",
    275: "Deelen",
    277: "Lauwersoog",
    278: "Heino",
    279: "Hoogeveen",
    280: "Eelde",
    283: "Hupsel",
    286: "Nieuw-Beerta",
    290: "Twente",
    310: "Vlissingen",
    319: "Westdorpe",
    323: "Wilhelminadorp",
    330: "Hoek van Holland",
    340: "Woensdrecht",
    344: "Rotterdam",
    348: "Cabauw",
    350: "Gilze-Rijen",
    356: "Herwijnen",
    370: "Eindhoven",
    375: "Volkel",
    377: "Ell",
    380: "Maastricht",
    391: "Arcen",
    392: "Horst"
}

def _parse_list(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


@dataclass(slots=True, frozen=True)
class Config:
    send_mails: bool
    sender_username: str
    sender_password: str = field(repr=False)  # keep it out of printed output
    recipients: tuple[str, ...]
    board_recipients: tuple[str, ...]

    @classmethod
    def from_env(cls) -> Config:
        config = cls(
            send_mails=os.getenv("SEND_MAILS", "").strip() == "1",
            sender_username=os.getenv("SENDER_USERNAME", "").strip(),
            sender_password=os.getenv("SENDER_PASSWORD", ""),
            recipients=_parse_list(os.getenv("RECIPIENTS", "")),
            board_recipients=_parse_list(os.getenv("BOARD_RECIPIENTS", "")),
        )

        if config.send_mails:
            required = {
                "SENDER_USERNAME": config.sender_username,
                "SENDER_PASSWORD": config.sender_password,
            }
            missing = [name for name, value in required.items() if not value]
            if missing:
                raise ValueError(f"Missing environment variables: {', '.join(missing)}")

        return config

@dataclass(slots=True)
class Station:
    name: str
    score: int
    rank: int = 0
    new_rank: int = 0
    gain: int = 0

    def __lt__(self, other: Station):
        if self.score == other.score:
            return self.name > other.name
        else:
            return self.score < other.score

    def reset(self):
        self.gain = 0
        self.rank = self.new_rank


@dataclass(slots=True, frozen=True)
class Update:
    station_name: str
    value: int


@dataclass(slots=True)
class Ranking:
    stations: list[Station] = field(default_factory=list)

    def update_values_and_ranks(self, new_values: list[Update], reset_ranks=True):
        self._update_values(new_values)
        self._update_ranks()
        if reset_ranks:
            self._reset_ranks()

    def update_values_ranks_and_write_files(self, new_values: list[Update]):
        self.update_values_and_ranks(new_values, reset_ranks=False)
        self._write_ranking_to_file()
        self._write_board_update()

    def _write_board_update(self):
        with open("board_update.txt", "w") as datafile:
            for station in self.stations:
                board_line = build_board_line(station)
                datafile.write(f"{board_line}\n")

    def _update_values(self, new_values: list[Update]):
        station_by_name = {station.name: station for station in self.stations}
        for update in new_values:
            try:
                station = station_by_name[update.station_name]
                station.gain = update.value
                station.score += station.gain
            except KeyError:
                self.stations.append(Station(name=update.station_name, score=update.value))

    def _update_ranks(self):
        self.stations.sort(reverse=True)
        for station in self.stations:
            station.new_rank = self.stations.index(station) + 1
            if station.new_rank > 1:
                higher_station = self.stations[self.stations.index(station) - 1]
                if station.score == higher_station.score:
                    station.new_rank = higher_station.new_rank

    def _write_ranking_to_file(self):
        with open("ranking.txt", "w") as datafile:
            for station in self.stations:
                datafile.write(f"{station.new_rank},{station.name},{station.score}\n")

    def _reset_ranks(self):
        for station in self.stations:
            station.reset()


class MailSender:
    ranking: Ranking
    update: list[Update]

    def __init__(self, config: Config, ranking: Ranking, update: list[Update], date_to_fetch: datetime.date):
        self.ranking = ranking
        self.update = update
        self.config = config
        self.date_to_fetch = date_to_fetch
        self.smtp_port = 465
        self.gmail_smtp = "smtp.gmail.com"

    def send_mails(self):
        if len(self.config.recipients) > 0:
            message = self._build_message()
            self._send_mails(self.config.recipients, message)
        if len(self.config.board_recipients) > 0:
            message = self._build_message(is_board_update=True)
            self._send_mails(self.config.board_recipients, message)

    def _send_mails(self, recipients: Sequence[str], message: MIMEMultipart):
        context = ssl.create_default_context()

        with smtplib.SMTP_SSL(self.gmail_smtp, self.smtp_port, context=context) as server:
            server.login(self.config.sender_username, self.config.sender_password)
            for recipient in recipients:
                del message["To"]
                message["To"] = recipient
                server.sendmail(self.config.sender_username, recipient, message.as_string())

    def _create_board_update_body(self) -> str:
        return "\n".join(build_board_line(station) for station in self.ranking.stations)

    def _create_body(self) -> str:
        return "\n".join(
            f"{item.station_name}: {item.value/10}" for item in sorted(self.update, key=lambda x: x.station_name)
        )

    def _build_message(self, is_board_update: bool = False) -> MIMEMultipart:
        if is_board_update:
            subject = f"Hellmann board update {self.date_to_fetch}"
            body = self._create_board_update_body()
        else:
            subject = f"Hellmann update {self.date_to_fetch}"
            body = self._create_body()
        message_text = MIMEMultipart("alternative")

        message_text.attach(MIMEText(body, "plain"))
        message = MIMEMultipart("mixed")

        message.attach(message_text)
        message["From"] = self.config.sender_username
        message["Subject"] = subject
        return message


def to_comma_string(value: float | int) -> str:
    return str(float(value) / 10.0).replace(".", ",")


def missing_value_string(station_data: dict[str, Any]):
    station_name = STATIONS_MAPPING[station_data["station_code"]]
    date = datetime.datetime.strptime(station_data["date"], "%Y-%m-%dT%H:%M:%S.000Z").date()
    return f"WARNING: No value for {station_name} on {date}"


def build_board_line(station: Station) -> str:
    line = f"{station.new_rank}. {station.name} {to_comma_string(station.score)}"

    if station.rank == 0:
        return f"[color=orange]{line}[/color]"

    if station.gain != 0:
        line += f" [color=grey][i]+{to_comma_string(station.gain)}[/i][/color]"

    if station.rank != station.new_rank:
        color = "green" if station.rank > station.new_rank else "red"
        space = " " if station.rank == 8 else ""  # avoid the (8) smiley
        line += f" [color={color}]({station.rank}{space})[/color]"

    return line


def get_data(start_date: datetime.date, end_date: datetime.date) -> list[dict[str, Any]]:
    knmi_url: str = "https://daggegevens.knmi.nl/klimatologie/daggegevens"
    start_datestring = datetime.date.strftime(start_date, "%Y%m%d")
    end_datestring = datetime.date.strftime(end_date, "%Y%m%d")
    payload = {
        "start": start_datestring,
        "end": end_datestring,
        "fmt": "json",
        "vars[TG]": "1",
    }
    for stn in STATIONS_MAPPING.keys():
        payload.update({f"stns[{stn}]": "1"})
    with requests.Session() as session:
        response = session.post(knmi_url, params=payload, timeout=10)
        response.raise_for_status()
        return response.json()


def get_knmi_update(start_date: datetime.date, date_to_fetch: datetime.date) -> dict[datetime.date, list[Update]]:
    raw_update = get_data(start_date, date_to_fetch)
    updates_by_date: dict[datetime.date, list[Update]] = defaultdict(list)
    for station_data in raw_update:
        if station_data["TG"] is None:
            print(missing_value_string(station_data))
            continue
        if (scored_points := -station_data["TG"]) <= 0:
            continue
        date = datetime.datetime.strptime(station_data["date"], "%Y-%m-%dT%H:%M:%S.000Z").date()
        update = Update(STATIONS_MAPPING[station_data["station_code"]], scored_points)
        updates_by_date[date].append(update)
    print(f"Found data for {', '.join(str(date) for date in sorted(updates_by_date.keys()))}")
    return updates_by_date


def print_update_summary(update: list[Update]):
    no_stations = len(update)
    average = sum([u.value for u in update]) / no_stations / 10.0
    print(f"{no_stations} stations scored an average of {average} points")


def main():
    config = Config.from_env()
    yesterday = datetime.date.today() - datetime.timedelta(days=1)
    year = yesterday.year if yesterday.month >= 11 else yesterday.year - 1
    start_date = datetime.date(year, 11, 1)
    season_end = datetime.date(year + 1, 3, 31)
    if yesterday > season_end:
        return
    date_to_fetch = yesterday
    update = get_knmi_update(start_date, date_to_fetch)
    today_update = update[date_to_fetch]
    if len(today_update) == 0:
        print("No update received")
        return
    print_update_summary(today_update)
    ranking = Ranking()
    this_date = start_date
    while this_date != date_to_fetch:
        this_update = update[this_date]
        if len(this_update) > 0:
            ranking.update_values_and_ranks(update[this_date])
        this_date = this_date + datetime.timedelta(days=1)
    ranking.update_values_ranks_and_write_files(today_update)
    if config.send_mails:
        mailer = MailSender(config, ranking, today_update, date_to_fetch)
        mailer.send_mails()


if __name__ == "__main__":
    main()

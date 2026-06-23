from rich.console import Console


class ProgressDisplay:
    def __init__(self):
        self.console = Console()

    def show_banner(self) -> None:
        self.console.print("TikTok Topic Crawler v1.0.0", style="bold cyan")

    def print_info(self, message: str) -> None:
        self.console.print(f"[cyan]INFO[/cyan] {message}")

    def print_success(self, message: str) -> None:
        self.console.print(f"[green]OK[/green] {message}")

    def print_warning(self, message: str) -> None:
        self.console.print(f"[yellow]WARN[/yellow] {message}")

    def print_error(self, message: str) -> None:
        self.console.print(f"[red]ERROR[/red] {message}")

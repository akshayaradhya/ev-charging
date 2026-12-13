"""Simulates an OCPP 1.6 charger that starts up and reports an available connector."""

import argparse
import asyncio
from datetime import UTC, datetime

import websockets
from ocpp.v16 import ChargePoint, call, call_result
from ocpp.v16.enums import ChargePointErrorCode, ChargePointStatus
from websockets.typing import Subprotocol


async def run(
    url: str,
    ocpp_identity: str,
    connector: int,
    hold: float,
    session: bool,
    disconnect_after_start: bool = False,
) -> None:
    """Run a demo transaction or disconnect after its accepted start."""
    async with websockets.connect(
        uri=f"{url.rstrip('/')}/{ocpp_identity}", subprotocols=[Subprotocol("ocpp1.6")]
    ) as socket:
        # The OCPP reader must run concurrently to match responses to outgoing calls.
        charger: ChargePoint = ChargePoint(id=ocpp_identity, connection=socket)
        reader: asyncio.Task[None] = asyncio.create_task(coro=charger.start())
        try:
            boot: object = await charger.call(
                payload=call.BootNotification(
                    charge_point_vendor="Demo", charge_point_model="Simulator"
                ),
                suppress=False,
            )
            # The external library is untyped; validate the expected response shape.
            if not isinstance(boot, call_result.BootNotification):
                raise RuntimeError("charger did not receive a valid boot response")
            print(f"Boot: {boot.status}", flush=True)
            if boot.status != "Accepted":
                return
            await charger.call(
                payload=call.StatusNotification(
                    connector_id=connector,
                    error_code=ChargePointErrorCode.no_error,
                    status=ChargePointStatus.available,
                ),
                suppress=False,
            )
            print("Connector status: Available", flush=True)
            if session:
                timestamp: str = datetime.now(UTC).isoformat()
                start: object = await charger.call(
                    payload=call.StartTransaction(
                        connector_id=connector,
                        id_tag="DEMO",
                        meter_start=10_000,
                        timestamp=timestamp,
                    ),
                    suppress=False,
                )
                if (
                    not isinstance(start, call_result.StartTransaction)
                    or start.id_tag_info["status"] != "Accepted"
                ):
                    raise RuntimeError("transaction start was not accepted")
                transaction_id: int = start.transaction_id
                if disconnect_after_start:
                    print(f"Started transaction: {transaction_id}; disconnecting", flush=True)
                    return
                await charger.call(
                    payload=call.MeterValues(
                        connector_id=connector,
                        transaction_id=transaction_id,
                        meter_value=[
                            {
                                "timestamp": datetime.now(UTC).isoformat(),
                                "sampled_value": [
                                    {
                                        "value": "12000",
                                        "measurand": "Energy.Active.Import.Register",
                                        "unit": "Wh",
                                    }
                                ],
                            }
                        ],
                    ),
                    suppress=False,
                )
                await charger.call(
                    payload=call.StopTransaction(
                        transaction_id=transaction_id,
                        meter_stop=13_500,
                        timestamp=datetime.now(UTC).isoformat(),
                    ),
                    suppress=False,
                )
                print(f"Completed transaction: {transaction_id}", flush=True)
            await asyncio.sleep(delay=hold)
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)


def main() -> None:
    """Parse simulator options and run the asynchronous charger."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://app:8000/ocpp")
    parser.add_argument("--ocpp-identity", default="demo-1")
    parser.add_argument("--connector", type=int, default=1)
    parser.add_argument("--hold", type=float, default=30)
    parser.add_argument("--session", action="store_true", help="Run a 3,500 Wh charging session.")
    parser.add_argument(
        "--disconnect-after-start",
        action="store_true",
        help="With --session, disconnect after an accepted start without stopping it.",
    )
    args: argparse.Namespace = parser.parse_args()
    if args.disconnect_after_start and not args.session:
        parser.error("--disconnect-after-start requires --session")
    asyncio.run(
        main=run(
            url=args.url,
            ocpp_identity=args.ocpp_identity,
            connector=args.connector,
            hold=args.hold,
            session=args.session,
            disconnect_after_start=args.disconnect_after_start,
        )
    )


if __name__ == "__main__":
    main()

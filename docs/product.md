# Denver CC product priorities

The first question for a rider is “Can I join this ride?” Give riders the evidence to choose a group and reach its start, even when a club publishes only a meetup.

## Evidence from one week

The December 15, 2026 public schedule covered December 15–21 in Denver time. Counts below refer to distinct ride IDs. Multiple routes can belong to one organizer event.

| Area | Rides | Posted route | Named start | Numeric pace |
| --- | ---: | ---: | ---: | ---: |
| Denver | 6 | 0 | 6 | 1 |
| Boulder | 15 | 15 | 0 | 0 |
| Fort Collins and mountains | 3 | 0 | 3 | 0 |
| Total | 24 | 15 | 9 | 1 |

All 24 had an organizer URL. Nine lacked measured distance, climb and surface. Only one supplied a numeric pace, 15 mph. This snapshot predates per-club verification. Use it to assess field coverage for that week. Current feed health and rider preferences need separate checks.

## Delivery order

### 1. Explain why a ride appears

Separate matches with all requested information from listings included because details are missing. Name the missing fields on each affected card. Keep the time order and the option to exclude unknowns. Source verification and filter completeness are independent.

**Acceptance.** In the sample week, the 18+ mph filter yields zero known matches and 23 unknowns. Strict mode yields zero. The 14 to under 18 mph filter yields one known match and 23 unknowns. A ride missing both pace and climb counts once. The filtered map, list and day totals agree. Exercise both phone widths with the map unavailable.

### 2. Show organizer distance estimates on meetup-only rides

The Denver coffee ride described an approximately 18-mile round trip. Another ride listed 40 miles and described a 10-mile segment. Both had a start pin and no route. Show a clearly labeled organizer estimate only when the event text identifies the total. Preserve ranges and approximate qualifiers.

**Acceptance.** Add synthetic cases for the two examples, a range, competing totals and a segment alone. Show 40 miles for the whole loop. Leave ambiguous totals unknown. Keep estimates separate from measured distance, strict filters, route forecasts and GPX. A removed estimate disappears at the next healthy refresh. This requires a separate optional field and source-specific parsing tests.

### 3. Make the meetup recognizable

For route-only listings, prefer an organizer-supplied venue or public address. Keep coordinates and directions available when the venue is unknown. Collect the organizer fields before considering third-party address lookup, which adds requests and can suggest the wrong entrance.

**Acceptance.** With a published venue, the venue is searchable and appears on the ride card. Without one, the coordinates remain usable. Moving the meetup updates directions and the saved-ride warning. A display label never changes the pin. Test all three cases without map tiles.

### 4. Compare route choices at the same event

Two Mike’s Bikes Boulder events each offered three routes. Two Sunday choices both showed 41 miles and 1,604 feet of climbing. Let riders compare variants when club, public event identity and start time agree. Preserve the organizer’s group names. A name such as “Espresso” provides no numeric pace.

**Acceptance.** A synthetic event with three route IDs offers three choices, even when two share the same stats. Saving, sharing and calendar export each refer to the chosen variant. Removing one route does not replace the saved selection with another. Leave ambiguous events separate.

## Recheck priorities

Before the next feature cycle, repeat the table on a dated publication. Group by start region and count distinct IDs with an actual route, nonempty start name and numeric pace. Record the number of unverified rides separately. If coverage changes, rerank the work. Validate the order with riders by asking them to find a suitable pace, identify the meetup and choose between variants. Record where they need the organizer page. These checks require no account or tracking.

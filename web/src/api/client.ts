// What the app asks the API with: the generated functions and types it uses (`npm run gen:api`
// writes generated.ts), and the error every failed request throws.

export * as api from "./generated";
/** Every type of the API, for those without a name below. */
export type * as Schemas from "./generated";
export type {
  Alert,
  Arrivals,
  ChainJourney,
  CirculationScopes,
  Circulations,
  Departure,
  Departures,
  GroupMember,
  Line,
  Problem,
  ScopeRoute,
  ScopedChain,
  Stop,
  StopPlace,
  Trip,
  TripCall,
  TripHistory,
  TripVehicle,
  Vehicle,
  VehicleAttributeValue,
  VehicleDetail,
} from "./generated";
export { ApiError } from "./request";
